import logging
import random
import re
from typing import Literal

from src.i18n import get_locale, t
from src.llm.gateway import LLMGateway
from src.llm.guard import check_rewrite
from src.nlu.amounts import extract_amount, scan
from src.nlu.control import control
from src.nlu.fields import extract_currencies
from src.nlu.lexicon import UNCERTAIN, alternatives
from src.nlu.profile import FieldName, ProfileDraft, read_answer
from src.nlu.rules import (
    classify,
    is_for_someone_else,
    is_negated,
    is_question,
    only_mentions_a_change,
)
from src.nlu.text import clean
from src.observability.trace import decided_by
from src.utils.text_normalizer import contains_any, normalize_text

logger = logging.getLogger(__name__)

IntentType = Literal[
    "credit_limit",
    "request_increase",
    "exchange_rate",
    "interview",
    "greeting",
    "goodbye",
    "confirm",
    "reject",
    "off_topic",
    "other",
]

VALID_INTENTS: tuple[str, ...] = (
    "credit_limit",
    "request_increase",
    "exchange_rate",
    "interview",
    "greeting",
    "goodbye",
    "confirm",
    "reject",
    "off_topic",
    "other",
)

BANKING_INTENTS: frozenset[str] = frozenset(
    {"credit_limit", "request_increase", "exchange_rate", "interview"}
)

GREETING_PHRASES = [
    "oi",
    "ola",
    "bom dia",
    "boa tarde",
    "boa noite",
    "hey",
    "hello",
    "hi",
    "eai",
    "e ai",
    "opa",
    "tudo bem",
    "tudo bom",
    "alo",
]

# "nao quero aumento": o orquestrador reconhece este formato e responde "tudo bem".
_PLAIN_REFUSAL = re.compile(r"^(?:nao|nem) (?:quero|preciso|desejo|gostaria|vou querer)(?!\w)")

# O gateway conhece mais rótulos do que este orquestrador trata. O que tem equivalente é
# traduzido; o resto vira abstenção, e o cliente vê o menu.
_CLOSEST_INTENT: dict[str, IntentType] = {"score_info": "credit_limit"}


_UNCERTAIN = alternatives(UNCERTAIN)

# Por que um valor citado nao serviu -> o que perguntar. "renda" e "despesas" tem textos
# proprios para negativo e alto demais.
_PROBLEM_MESSAGES = {
    "too_low": "parser.value_too_low",
    "currency": "parser.value_in_reais",
    "period": "parser.value_monthly",
    "relative": "parser.value_total",
    "ambiguous": "parser.value_single",
}


def _problem_message(draft: ProfileDraft, name: FieldName, prefix: str) -> str | None:
    problem = draft.problems.get(name)
    if problem is None:
        return None
    return t(_PROBLEM_MESSAGES.get(problem, f"parser.{prefix}_{problem}"))


class NaturalLanguageParser:
    """Respostas da entrevista e dos fluxos, com a mensagem de ajuda quando nao servem.

    So traduz o que `src.nlu` leu para o formato que o orquestrador espera.
    """

    @staticmethod
    def _parse_money(name: FieldName, prefix: str, text: str) -> tuple[float | None, str]:
        draft = read_answer(name, text)
        value = getattr(draft, name)
        if value is not None:
            return float(value), ""
        if message := _problem_message(draft, name, prefix):
            return None, message
        unsure = _UNCERTAIN.search(clean(text))
        return None, t(f"parser.{prefix}_unsure" if unsure else f"parser.{prefix}_missing")

    @classmethod
    def parse_income(cls, text: str) -> tuple[float | None, str]:
        return cls._parse_money("renda_mensal", "income", text)

    @classmethod
    def parse_expenses(cls, text: str) -> tuple[float | None, str]:
        return cls._parse_money("despesas", "expenses", text)

    @staticmethod
    def parse_employment_type(text: str) -> tuple[str | None, str]:
        kind = read_answer("tipo_emprego", text).tipo_emprego
        if kind is not None:
            return kind, ""
        asks_for_help = _UNCERTAIN.search(clean(text)) or control(text) == "repeat"
        return None, t("parser.employment_options" if asks_for_help else "parser.employment_missing")

    @staticmethod
    def parse_dependents(text: str) -> tuple[int | None, str]:
        draft = read_answer("num_dependentes", text)
        if draft.num_dependentes is not None:
            return draft.num_dependentes, ""
        if message := _problem_message(draft, "num_dependentes", "dependents"):
            return None, message
        asks_what_it_is = contains_any(
            clean(text), ["o que e", "como assim", "nao entendi", "dependente", "dependent"]
        )
        return None, t(
            "parser.dependents_explained" if asks_what_it_is else "parser.dependents_missing"
        )

    @staticmethod
    def parse_has_debts(text: str) -> tuple[bool | None, str]:
        answer = read_answer("tem_dividas", text).tem_dividas
        if answer is not None:
            return answer, ""
        unsure = _UNCERTAIN.search(clean(text))
        return None, t("parser.debts_explained" if unsure else "parser.debts_missing")

    @staticmethod
    def parse_limit_value(text: str) -> tuple[float | None, str]:
        """O novo limite pedido. Recusa, pergunta e conta de outra coisa nao sao pedidos.

        O orquestrador atual executa o valor que sair daqui, entao esta e a ultima porta:
        "nao quero 12 mil" e "meu limite era 900?" tem um numero e nao pedem nada.
        """
        missing = None, t("parser.limit_missing")
        if is_question(text) or is_negated(text) or control(text) in ("no", "cancel"):
            return missing
        if is_for_someone_else(text):
            return missing
        # As regras se abstêm em "o anúncio dizia limite de 8 mil", e abstenção aqui deixa passar.
        if only_mentions_a_change(text):
            return missing
        # `exchange_rate` passa: "900 dollars" cita uma moeda, e a resposta util e pedir em R$.
        # `credit_limit` nao: "9 mil de limite e muito" fala do limite e nao pede nada.
        if classify(text).intent not in (None, "request_increase", "exchange_rate"):
            return missing

        amount = extract_amount(text)
        if amount is None:
            several = len(scan(text).found) > 1 or scan(text).unclear
            return None, t("parser.value_single") if several else missing[1]
        if amount.period is not None:
            return missing
        if amount.kind != "absolute":
            return None, t("parser.value_total")
        if amount.currency not in (None, "BRL"):
            return None, t("parser.value_in_reais")
        if amount.value <= 0:
            return None, t("parser.limit_not_positive")
        if amount.value > 1_000_000:
            return None, t("parser.limit_out_of_range")
        return float(amount.value), ""

    @staticmethod
    def parse_currency(text: str) -> tuple[str | None, str]:
        codes = extract_currencies(text).codes
        return (codes[0], "") if codes else (None, t("parser.currency_missing"))


class LLMService:
    """Fachada fina: classificação por regras aqui, modelo só através do `LLMGateway`."""

    def __init__(self, gateway: LLMGateway | None = None) -> None:
        self.gateway = gateway or LLMGateway()
        self.parser = NaturalLanguageParser()

    def _should_use_langchain(self) -> bool:
        return self.gateway.enabled

    def warmup(self) -> None:
        """Pré-carrega os clientes do modelo no startup, sem chamada de rede."""
        self.gateway.warmup()

    # ------------------------------------------------------------------ intent

    async def classify_intent(
        self, message: str | None, allow_llm: bool = True
    ) -> IntentType | None:
        """Classifica a intencao: regras primeiro (0 ms), LLM so quando ambiguo.

        Regras cobrem a grande maioria das mensagens ("meu limite", "sim", "tchau").
        O LLM entra para frases sem palavra-chave ("era so isso", "acho que nao").
        """
        if not message or not message.strip():
            return None

        rule_intent = self.classify_with_rules(message)
        if rule_intent is not None:
            decided_by("rule")
            return rule_intent

        return await self._classify_with_langchain(message) if allow_llm else None

    def classify_with_rules(self, message: str) -> IntentType | None:
        """Delega para `src.nlu.rules`, no vocabulario que o orquestrador atual conhece.

        As intencoes novas (fraude, atendente, reduzir limite...) viram `None` aqui: ele
        ainda nao tem o que fazer com elas, e `None` leva ao menu em vez de a um fluxo. Score
        tem equivalente: a tela de limite tambem o mostra.
        """
        match = classify(message)
        if match.negated and _PLAIN_REFUSAL.search(clean(message)):
            return match.negated  # type: ignore[return-value]
        if match.intent in VALID_INTENTS:
            logger.debug("Rule-based intent: %s %s", match.intent, match.terms)
            return match.intent  # type: ignore[return-value]
        return _CLOSEST_INTENT.get(match.intent or "")

    async def _classify_with_langchain(self, message: str) -> IntentType | None:
        found = await self.gateway.classify(message, locale=get_locale())
        if found is None:
            return None
        return found.intent if found.intent in VALID_INTENTS else _CLOSEST_INTENT.get(found.intent)

    # ------------------------------------------------------------- humanization

    async def humanize_response(
        self,
        user_message: str,
        technical_response: str,
        user_name: str | None = None,
        *,
        allow_llm: bool = True,
    ) -> str:
        """A resposta técnica com uma abertura cordial, quando houver uma segura.

        `allow_llm=False` é para turnos que coletam identidade: neles o modelo não é
        chamado, nem com os dados mascarados.
        """
        if allow_llm and self._should_use_langchain():
            humanized = await self._humanize_with_langchain(
                user_message, technical_response, user_name
            )
            # O gateway já conferiu a abertura; esta conferência é sobre o texto final, o
            # que vai para a tela, venha ele de onde vier.
            if humanized and self._preserves_facts(technical_response, humanized):
                return humanized

        return self._humanize_fallback(user_message, technical_response, user_name)

    @staticmethod
    def _preserves_facts(technical: str, humanized: str) -> bool:
        """O texto final diz exatamente o que o código disse? Ver `src/llm/guard.py`."""
        return check_rewrite(technical, humanized, get_locale()).passed

    async def _humanize_with_langchain(
        self, user_message: str, technical_response: str, user_name: str | None
    ) -> str | None:
        rewrite = await self.gateway.rewrite(
            technical_response,
            user_text=user_message,
            locale=get_locale(),
            known_names=(user_name,) if user_name else (),
        )
        return rewrite.text if rewrite.status == "rewritten" else None

    def _humanize_fallback(
        self, user_message: str, technical_response: str, user_name: str | None
    ) -> str:
        """Cumprimento por template, só quando o cliente cumprimentou.

        Resposta que já abre com uma saudação sai como está: "Olá! Tudo bem? Olá! Para
        começar..." é o tipo de detalhe que entrega um robô.
        """
        if not contains_any(normalize_text(user_message), GREETING_PHRASES):
            return technical_response
        first_words = " ".join(normalize_text(technical_response).split()[:2])
        if contains_any(first_words, GREETING_PHRASES):
            return technical_response

        name = f", {user_name.split()[0]}" if user_name else ""
        greeting = t(f"greeting_prefix.{random.choice('abc')}", name=name)
        return f"{greeting}{technical_response}"
