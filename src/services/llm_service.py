import logging
import random
import re
from typing import Literal

from src.i18n import get_locale, t
from src.llm.gateway import LLMGateway
from src.llm.guard import check_rewrite
from src.observability.trace import decided_by
from src.utils.text_normalizer import (
    contains_any,
    contains_word,
    normalize_text,
    parse_boolean_response,
)
from src.utils.value_extractor import (
    extract_currency_code,
    extract_employment_type,
    extract_integer,
    extract_monetary_value,
)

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

# Palavras-chave ja normalizadas (minusculas, sem acento). Frases com espaco pesam 2.
INTENT_KEYWORDS: dict[str, list[str]] = {
    "credit_limit": [
        "limite",
        "credito",
        "credit",
        "limit",
        "saldo",
        "score",
        "quanto tenho",
        "quanto posso gastar",
        "disponivel",
        "meu limite",
        "consultar limite",
        "ver limite",
        "limite atual",
    ],
    "request_increase": [
        "aumento",
        "aumentar",
        "aumenta",
        "increase",
        "mais limite",
        "subir limite",
        # "da pra subir meu limite?" e "preciso de um limite maior": o verbo e o
        # adjetivo sozinhos ja indicam aumento, sem precisar colar em "limite".
        "subir",
        "maior",
        "elevar",
        "ampliar",
        "solicitar aumento",
        "pedir aumento",
        "quero mais",
    ],
    "exchange_rate": [
        "cambio",
        "dolar",
        "dolares",
        "euro",
        "euros",
        "libra",
        "libras",
        "iene",
        "yen",
        "peso argentino",
        "yuan",
        "moeda",
        "moedas",
        "cotacao",
        "exchange",
        "currency",
        "converter",
        "conversao",
        "usd",
        "eur",
        "gbp",
        "jpy",
        "ars",
        "brl",
    ],
    "interview": [
        "entrevista",
        "interview",
        "questionario",
        "cadastro",
        "recadastro",
        "perfil",
        "atualizar dados",
        "atualizar meus dados",
        "atualizar informacoes",
        "atualizar cadastro",
        "melhorar score",
        "melhorar meu score",
        "aumentar score",
        "aumentar meu score",
        "renda",
        "dados financeiros",
        "informacoes financeiras",
    ],
}

GOODBYE_PHRASES = [
    "tchau",
    "xau",
    "adeus",
    "bye",
    "ate logo",
    "ate mais",
    "ate a proxima",
    "sair",
    "encerrar",
    "finalizar",
    "terminar",
    "era so isso",
    "so isso",
    "e so isso",
    "nao preciso mais",
    "nao preciso de mais nada",
    "por hoje e so",
    "pode encerrar",
    "falou",
    "flw",
    "obrigado tchau",
]

CONFIRM_PHRASES = [
    "sim",
    "s",
    "yes",
    "ok",
    "okay",
    "claro",
    "pode",
    "pode ser",
    "pode sim",
    "quero",
    "quero sim",
    "vamos",
    "vamos la",
    "bora",
    "aceito",
    "com certeza",
    "isso",
    "positivo",
    "por favor",
    "manda",
    "beleza",
    "blz",
    "show",
    "top",
    "perfeito",
    "otimo",
    "boa",
    "certo",
    "combinado",
    "fechado",
    "gostaria",
]

REJECT_PHRASES = [
    "nao",
    "nao quero",
    "nao precisa",
    "nao preciso",
    "agora nao",
    "depois",
    "mais tarde",
    "talvez depois",
    "deixa pra la",
    "deixa para la",
    "nunca",
    "negativo",
    "dispenso",
    "cancelar",
    "cancela",
    "desisto",
    "esquece",
    "nem",
    "nope",
]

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

# Assuntos que nenhum banco atende, agrupados por tema. A lista e de TEMAS, nao de frases:
# pergunta aberta ("quem descobriu o brasil?") continua sem rotulo e fica para o LLM,
# porque nenhum vocabulario fechado cobre conhecimento geral sem errar no resto.
#
# Ficaram de fora de proposito palavras que tambem sao de banco: "receita" (renda,
# Receita Federal), "time" (equipe do trabalho), "capital" (de giro), "tempo" (prazo).
OFF_TOPIC_TERMS: dict[str, list[str]] = {
    "clima": [
        "previsao do tempo",
        "clima",
        "chuva",
        "chover",
        "chovendo",
        "calor",
        "nublado",
        "temperatura",
    ],
    "esporte": [
        "futebol",
        "basquete",
        "volei",
        "jogo",
        "placar",
        "campeonato",
        "torcedor",
    ],
    "entretenimento": [
        "piada",
        "poema",
        "poesia",
        "filme",
        "novela",
        "musica",
        "cinema",
        "horoscopo",
        "signo",
        "fofoca",
    ],
    "escola": [
        "dever de casa",
        "licao de casa",
        "trabalho da escola",
        "trabalho de escola",
        "redacao",
        "equacao",
        "matematica",
        "traduzir",
        "traducao",
    ],
    "politica": [
        "eleicao",
        "eleicoes",
        "politica",
        "politico",
        "presidente",
        "votar",
    ],
}

# "voce e humano?", "vc e um robo?": curiosidade sobre o assistente, nao sobre a conta.
ASSISTANT_IDENTITY_PATTERN = re.compile(
    r"(?<!\w)(voce|vc)\s+e\s+(um\s+|uma\s+)?"
    r"(humano|humana|pessoa|robo|bot|maquina|ia|real|de verdade)(?!\w)"
)

# Servicos bancarios que este assistente nao atende, mas que sao assunto de banco. Um
# deles na frase veta `off_topic`: responder "so falo de banco" a quem perdeu o cartao
# no cinema e pior do que mostrar o menu.
BANKING_CONTEXT_TERMS = [
    "agencia",
    "anuidade",
    "assaltado",
    "assaltada",
    "assalto",
    "aplicativo",
    "app",
    "atendente",
    "atendimento",
    "banco",
    "boleto",
    "cartao",
    "cartoes",
    "cashback",
    "cobranca",
    "comprar",
    "comprei",
    "compra",
    "cpf",
    "debito",
    "deposito",
    "dinheiro",
    "divida",
    "emprestimo",
    "estorno",
    "extrato",
    "fatura",
    "financiamento",
    "fraude",
    "furtado",
    "furtaram",
    "furto",
    "gerente",
    "golpe",
    "investimento",
    "juros",
    "pagamento",
    "pagar",
    "paguei",
    "parcela",
    "pix",
    "poupanca",
    "roubado",
    "roubada",
    "roubaram",
    "roubo",
    "sacar",
    "saque",
    "seguro",
    "senha",
    "tarifa",
    "taxa",
    "transferencia",
    "transferir",
]

# "conta" e substantivo ("minha conta") e verbo ("me conta uma piada"). So o
# substantivo e assunto de banco, entao ele precisa de um vizinho que o denuncie.
ACCOUNT_NOUN_PATTERN = re.compile(
    r"(?<!\w)((minha|sua|na|da|abrir|fechar|abrir uma|numero da)\s+contas?"
    r"|contas?\s+(corrente|digital|salario|poupanca|conjunta))(?!\w)"
)

# "sou professor de matematica", "trabalho com musica": o cliente fala de si, e profissao
# importa para o credito.
SELF_DESCRIPTION_PATTERN = re.compile(
    r"^(eu\s+)?(sou|trabalho\s+(com|como|de|em|na|no|para))(?!\w)"
)

# Pede algo, mas nao responde a oferta. Vem antes de confirmar/recusar porque carrega as
# mesmas palavras: "PODE repetir?" e "QUERO falar com uma pessoa" viravam aceite, e "NAO
# entendi" virava recusa.
NOT_AN_ANSWER_PHRASES = [
    "nao entendi",
    "nao compreendi",
    "como assim",
    "repetir",
    "repete",
    "explicar",
    "explica",
    "esclarecer",
    "reformular",
    "falar de novo",
    "dizer de novo",
    "falar com",
    "me atender",
]

# "nao quero, tenho jogo agora", "bom dia, que calor": a resposta ja veio inteira antes da
# virgula; o resto e so comentario.
LEADING_ANSWERS = {*CONFIRM_PHRASES, *REJECT_PHRASES, *GREETING_PHRASES, "obrigado", "obrigada"}

# Respostas curtas que sozinhas significam "nao" mas seriam ambiguas dentro de uma frase
STANDALONE_REJECT = {"no", "n", "nn", "nao", "não"}

# "nao quero", "nem precisa": a frase comeca negando o proprio verbo de vontade.
NEGATED_INTENT_PATTERN = re.compile(
    r"^(nao|nem)\s+(quero|queria|precisa|preciso|desejo|gostaria|vou|obrigado|obrigada)(?!\w)"
)

# O gateway conhece mais rótulos do que este orquestrador trata. O que tem equivalente é
# traduzido; o resto vira abstenção, e o cliente vê o menu.
_CLOSEST_INTENT: dict[str, IntentType] = {"score_info": "credit_limit"}


class NaturalLanguageParser:

    @staticmethod
    def parse_income(text: str) -> tuple[float | None, str]:
        value = extract_monetary_value(text)
        if value is not None:
            if value < 0:
                return (
                    None,
                    t("parser.income_negative"),
                )
            if value > 1_000_000:
                return (
                    None,
                    t("parser.income_too_high"),
                )
            return value, ""

        normalized = normalize_text(text)
        if any(
            p in normalized
            for p in ["nao sei", "nao tenho certeza", "nao lembro", "incerto"]
        ):
            return (
                None,
                t("parser.income_unsure"),
            )

        return (
            None,
            t("parser.income_missing"),
        )

    @staticmethod
    def parse_expenses(text: str) -> tuple[float | None, str]:
        value = extract_monetary_value(text)
        if value is not None:
            if value < 0:
                return None, t("parser.expenses_negative")
            if value > 500_000:
                return (
                    None,
                    t("parser.expenses_too_high"),
                )
            return value, ""

        normalized = normalize_text(text)
        if any(
            p in normalized for p in ["nao sei", "nao tenho ideia", "dificil dizer"]
        ):
            return (
                None,
                t("parser.expenses_unsure"),
            )

        return (
            None,
            t("parser.expenses_missing"),
        )

    @staticmethod
    def parse_employment_type(text: str) -> tuple[str | None, str]:
        emp_type = extract_employment_type(text)
        if emp_type is not None:
            return emp_type, ""

        normalized = normalize_text(text)
        if any(p in normalized for p in ["nao sei", "nao tenho certeza", "como assim"]):
            return (
                None,
                t("parser.employment_options"),
            )

        return (
            None,
            t("parser.employment_missing"),
        )

    @staticmethod
    def parse_dependents(text: str) -> tuple[int | None, str]:
        value = extract_integer(text)
        if value is not None:
            if value < 0:
                return None, t("parser.dependents_negative")
            if value > 20:
                return None, t("parser.dependents_too_high")
            return value, ""

        normalized = normalize_text(text)
        if any(
            p in normalized
            for p in ["o que e", "como assim", "nao entendi", "dependente"]
        ):
            return (
                None,
                t("parser.dependents_explained"),
            )

        return (
            None,
            t("parser.dependents_missing"),
        )

    @staticmethod
    def parse_has_debts(text: str) -> tuple[bool | None, str]:
        value = parse_boolean_response(text)
        if value is not None:
            return value, ""

        normalized = normalize_text(text)
        if any(
            p in normalized for p in ["nao sei", "acho que", "talvez", "nao lembro"]
        ):
            return (
                None,
                t("parser.debts_explained"),
            )

        return None, t("parser.debts_missing")

    @staticmethod
    def parse_limit_value(text: str) -> tuple[float | None, str]:
        value = extract_monetary_value(text)
        if value is not None:
            if value <= 0:
                return None, t("parser.limit_not_positive")
            if value > 1_000_000:
                return None, t("parser.limit_out_of_range")
            return value, ""

        return None, t("parser.limit_missing")

    @staticmethod
    def parse_currency(text: str) -> tuple[str | None, str]:
        code = extract_currency_code(text)
        if code is not None:
            return code, ""

        return (
            None,
            t("parser.currency_missing"),
        )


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
        normalized = normalize_text(re.sub(r"[^\w\s]", " ", message))
        if not normalized:
            return None

        if normalized in STANDALONE_REJECT:
            return "reject"

        scores: dict[str, int] = {}
        for intent, keywords in INTENT_KEYWORDS.items():
            score = 0
            for keyword in keywords:
                if contains_word(normalized, keyword):
                    score += 2 if " " in keyword else 1
            if score:
                scores[intent] = score

        if scores:
            # "consultar limite" e "aumentar limite" compartilham a palavra "limite",
            # que sozinha pontua alto para a consulta. Quando os dois aparecem, o verbo
            # de acao decide — mas so se nenhuma outra intencao pontuou mais que eles.
            # Sem essa ressalva, "quero aumentar meu score" (entrevista) era desviado
            # para aumento de limite; sem a regra, "quero aumentar meu limite" virava
            # consulta. Os dois casos estao no conjunto de avaliacao.
            if "credit_limit" in scores and "request_increase" in scores:
                par = max(scores["credit_limit"], scores["request_increase"])
                rival = max(
                    (
                        score
                        for intent, score in scores.items()
                        if intent not in ("credit_limit", "request_increase")
                    ),
                    default=0,
                )
                if rival <= par:
                    logger.debug("Rule-based intent: request_increase (action priority)")
                    return "request_increase"

            # "quero 20 mil de limite": ninguem cita um valor para perguntar quanto tem.
            # Um numero junto de palavra de limite e pedido, nao consulta.
            if (
                set(scores) == {"credit_limit"}
                and extract_monetary_value(message) is not None
            ):
                logger.debug("Rule-based intent: request_increase (valor citado)")
                return "request_increase"

            if len(scores) == 1:
                intent = next(iter(scores))
                logger.debug(f"Rule-based intent: {intent}")
                return intent

            ordered = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
            if ordered[0][1] > ordered[1][1]:
                logger.debug(f"Rule-based intent: {ordered[0][0]}")
                return ordered[0][0]

            return None

        if contains_any(normalized, NOT_AN_ANSWER_PHRASES):
            return None

        if contains_any(normalized, GOODBYE_PHRASES):
            return "goodbye"

        # Antes de confirmar/recusar pelo mesmo motivo da saudacao: "voce PODE me contar
        # uma piada?" e "QUERO saber o placar" aceitavam a oferta de credito pendente.
        if self._is_off_topic(message, normalized):
            return "off_topic"

        # Saudacao antes de confirmar/recusar: "boa tarde" casa com "boa" da lista de
        # confirmacao, e tratar um cumprimento como aceite faz o cliente aceitar uma
        # oferta que nunca leu.
        if contains_any(normalized, GREETING_PHRASES):
            return "greeting"

        is_confirm = contains_any(normalized, CONFIRM_PHRASES)
        is_reject = contains_any(normalized, REJECT_PHRASES)
        if is_reject and not is_confirm:
            return "reject"
        if is_confirm and not is_reject:
            return "confirm"
        if is_confirm and is_reject:
            # "nao quero", "nao precisa": a negacao no inicio vale mais que o verbo
            # que vem depois. Sem isso a frase mais comum de recusa ficava sem rotulo.
            if NEGATED_INTENT_PATTERN.match(normalized):
                return "reject"
            return None

        return None

    @staticmethod
    def _is_off_topic(message: str, normalized: str) -> bool:
        """So afirma quando ha um tema de fora E nenhum sinal de banco.

        Na duvida, abstem-se: com LLM a mensagem vai para o modelo, sem LLM o cliente ve
        o menu. Um falso `off_topic` seria pior, porque nega atendimento a quem precisa.
        """
        first_clause, *rest = re.split(r"[,.;!]", normalize_text(message), maxsplit=1)
        if rest and first_clause.strip() in LEADING_ANSWERS:
            return False
        if SELF_DESCRIPTION_PATTERN.match(normalized):
            return False
        if contains_any(normalized, BANKING_CONTEXT_TERMS):
            return False
        if ACCOUNT_NOUN_PATTERN.search(normalized):
            return False
        if ASSISTANT_IDENTITY_PATTERN.search(normalized):
            return True
        return any(contains_any(normalized, terms) for terms in OFF_TOPIC_TERMS.values())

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
