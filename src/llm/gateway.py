"""A única porta entre o assistente e um modelo de linguagem.

O modelo é tratado como um terceiro que recebe dado de cliente, erra, some e cobra. Tudo o
que decorre disso mora aqui, para nenhum chamador poder esquecer: corte de tamanho, retirada
de identidade, prazo do turno, disjuntor, provedor reserva, orçamento, validação e registro.

São só dois serviços. `classify` devolve um rótulo fechado ou nada. `rewrite` pede uma frase
de abertura e devolve o texto do código, intacto, com ou sem ela na frente. Nenhum dos dois
levanta exceção por culpa do modelo: sem ele, o assistente segue com regras e textos prontos.
"""

import asyncio
import hashlib
import json
import logging
import re
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Iterable, Sequence
from dataclasses import dataclass, replace
from typing import Any, Literal

from pydantic import ValidationError

from src.config import Settings, get_settings
from src.i18n import Locale, t, use_locale
from src.llm.breaker import CircuitBreaker, DailyBudget
from src.llm.guard import NOT_RUN, GuardVerdict, check_opening, states_facts
from src.llm.prompts import (
    CLASSIFY_SYSTEM,
    INTENT_SCHEMA,
    OPENING_SYSTEM,
    PROMPT_VERSION,
    IntentResult,
    classify_input,
    opening_input,
)
from src.llm.providers import (
    MAX_OUTPUT_TOKENS,
    Provider,
    ProviderReply,
    build_providers,
    cost_usd,
)
from src.llm.redaction import IDENTITY_KINDS, Redaction, redact
from src.nlu.text import normalize_text
from src.observability.trace import TurnTrace, add_step, current_trace, decided_by
from src.utils.rate_window import RateWindow

logger = logging.getLogger(__name__)

SkipReason = Literal[
    "disabled", "loading", "budget_spent", "rate_limited", "breaker_open", "deadline", "identity", "greeted", "facts"
]
RewriteStatus = Literal["rewritten", "rejected", "unavailable", "skipped", "disabled"]

# Menos que isto não dá tempo de uma resposta voltar; melhor nem começar a chamada.
MIN_CALL_SECONDS = 0.1
# Estimativa por cima (o português gasta mais tokens por letra que o inglês).
CHARS_PER_TOKEN = 3
MAX_SENT_EXCERPT = 120

_GREETING = re.compile(
    r"^(?:ola|oi|bom dia|boa tarde|boa noite|hello|hi|hey|good (?:morning|afternoon|evening))\b"
)
# O nome mascarado no texto do código é só um vocativo; os outros tipos são coleta de dados.
_COLLECTED_IDENTITY = IDENTITY_KINDS - {"NAME"}
# "claude-haiku-4-5-20251001": a data da versão não interessa ao trace, e a máscara de
# identidade a leria como um CEP.
_SNAPSHOT_DATE = re.compile(r"-20\d{2}-?\d{2}-?\d{2}$")


@dataclass(frozen=True)
class Classification:
    """`confidence` é a que o modelo declara: serve de corte, não é probabilidade medida."""

    intent: str
    language: str
    confidence: float
    source: Literal["model", "cache"]
    model: str


@dataclass(frozen=True)
class Rewrite:
    """`text` é sempre seguro de mostrar: o texto do código, com ou sem abertura."""

    text: str
    status: RewriteStatus
    guard: GuardVerdict = NOT_RUN


class IntentCache:
    """LRU com validade. A chave é um hash: a mensagem do cliente não fica em memória."""

    def __init__(self, max_size: int, ttl_seconds: float, clock: Callable[[], float]) -> None:
        self._max_size = max_size
        self._ttl = ttl_seconds
        self._clock = clock
        self._entries: OrderedDict[str, tuple[float, Classification]] = OrderedDict()

    def get(self, key: str) -> Classification | None:
        entry = self._entries.get(key)
        if entry is None:
            return None
        stored_at, value = entry
        if self._clock() - stored_at > self._ttl:
            del self._entries[key]
            return None
        self._entries.move_to_end(key)
        return value

    def set(self, key: str, value: Classification) -> None:
        self._entries[key] = (self._clock(), value)
        self._entries.move_to_end(key)
        while len(self._entries) > self._max_size:
            self._entries.popitem(last=False)


def cache_key(text: str, locale: Locale, model: str) -> str:
    """Depende do texto INTEIRO e de tudo que pode mudar a resposta para o mesmo texto.

    A chave já foi os primeiros 80 caracteres, e a mensagem de um cliente decidia a intenção
    da de outro que começasse com a mesma saudação.
    """
    parts = json.dumps([normalize_text(text), locale, model, PROMPT_VERSION])
    return hashlib.sha256(parts.encode()).hexdigest()


def truncate(text: str, limit: int) -> str:
    """Corta em um espaço, para não deixar meia palavra que escape da retirada de identidade."""
    if len(text) <= limit:
        return text
    head = text[:limit]
    return head.rsplit(None, 1)[0] if any(char.isspace() for char in head) else head


def _display_name(model: str) -> str:
    return _SNAPSHOT_DATE.sub("", model)


@dataclass(frozen=True)
class _Answer:
    provider: Provider
    reply: ProviderReply
    ms: float


class LLMGateway:
    def __init__(
        self,
        settings: Settings | None = None,
        *,
        providers: Sequence[Provider] | None = None,
        budget: DailyBudget | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._settings = settings or get_settings()
        self._providers = (
            list(providers) if providers is not None else build_providers(self._settings)
        )
        self._budget = budget or DailyBudget(self._settings.llm_daily_token_budget)
        self._loading = False
        # Uma janela só, para todos os visitantes. O orçamento do dia não impede que uma rajada o
        # gaste em minutos, e com ele iriam as chamadas de todo mundo até a meia-noite.
        self._calls = RateWindow(self._settings.llm_calls_per_minute, 60, clock=clock)
        self._breakers = {
            provider.name: CircuitBreaker(
                failure_threshold=self._settings.llm_breaker_failures,
                cooldown_seconds=self._settings.llm_breaker_cooldown_seconds,
                clock=clock,
            )
            for provider in self._providers
        }
        self._cache = IntentCache(
            self._settings.intent_cache_max_size, self._settings.intent_cache_ttl_seconds, clock
        )

    # ------------------------------------------------------------------ estado

    @property
    def enabled(self) -> bool:
        """Vale a pena tentar o modelo agora?"""
        return self._blocked_by() is None

    def _blocked_by(self) -> SkipReason | None:
        if not self._providers:
            return "disabled"
        if self._loading:
            return "loading"
        if self._budget.exhausted:
            return "budget_spent"
        if self._calls.wait() > 0:
            return "rate_limited"
        if all(breaker.state == "open" for breaker in self._breakers.values()):
            return "breaker_open"
        return None

    def _next_provider(self) -> Provider | None:
        """Quem responderia agora: o primeiro que não está com o disjuntor aberto."""
        available = [p for p in self._providers if self._breakers[p.name].state != "open"]
        return next(iter(available or self._providers), None)

    def status(self) -> dict[str, Any]:
        """Situação do modelo, sem segredo nenhum. `breaker` é o do provedor preferido."""
        reason = self._blocked_by()
        active = self._next_provider()
        return {
            "enabled": reason is None,
            "mode": "full" if reason is None else "rules_only",
            "reason": reason,
            "provider": active.name if active else None,
            "model": active.model if active else None,
            "breaker": (
                self._breakers[self._providers[0].name].state if self._providers else "disabled"
            ),
            "providers": [
                {"name": p.name, "model": p.model, "breaker": self._breakers[p.name].state}
                for p in self._providers
            ],
            "budget": {
                "tokens_used": self._budget.spent,
                "tokens_limit": self._budget.limit,
            },
            "prompt_version": PROMPT_VERSION,
        }

    async def warmup(self) -> None:
        """Carrega o adaptador fora do caminho dos clientes, que até lá são atendidos por regras.

        No plano gratuito do Render esse import leva uns 16 s. Feito antes de abrir a porta, ele
        era metade da espera de quem acordava o servidor. Feito na primeira mensagem, pararia o
        laço de eventos para todos.
        """
        self._loading = bool(self._providers)
        try:
            await asyncio.to_thread(self._load_clients)
        finally:
            self._loading = False

    def _load_clients(self) -> None:
        for provider in self._providers:
            try:
                provider.warmup()
                logger.info("LLM client ready: %s (%s)", provider.name, provider.model)
            except Exception as error:
                logger.warning("LLM warmup failed for %s: %s", provider.name, type(error).__name__)

    # ------------------------------------------------------------------ serviços

    async def classify(
        self, text: str, *, locale: Locale, known_names: Iterable[str] = ()
    ) -> Classification | None:
        """Intenção da mensagem, ou `None`: desligado, falhou, inválido ou em dúvida."""
        if not text.strip():
            return None
        with use_locale(locale):
            return await self._classify(text, locale, known_names)

    async def _classify(
        self, text: str, locale: Locale, known_names: Iterable[str]
    ) -> Classification | None:
        cached = self._cached(text, locale)
        if cached is not None:
            decided_by("cache")
            add_step("intent", t("trace.intent_cache"), t(f"trace.intent.{cached.intent}"), ms=0.0)
            return cached
        reason = self._blocked_by()
        if reason:
            self._skip(t("trace.llm_classify"), reason)
            return None

        sent = self._outbound(text, self._names(known_names)).text
        answer = await self._ask(
            t("trace.llm_classify"),
            CLASSIFY_SYSTEM,
            classify_input(sent, locale),
            lambda provider, system, user: provider.structured(system, user, INTENT_SCHEMA),
            timeout=self._settings.llm_intent_timeout_seconds,
        )
        if answer is None:
            return None

        self._log_answer(t("trace.llm_classify"), answer, sent)
        try:
            # Comparação exata com a lista fechada. Procurar o rótulo dentro do texto já fez
            # "isto não é request_increase, é off_topic" virar um pedido de aumento.
            result = IntentResult.model_validate(answer.reply.content)
        except ValidationError:
            logger.warning("Model %s broke the intent schema; abstaining", answer.provider.model)
            add_step("intent", t("trace.intent_model"), t("trace.intent_invalid"), status="error")
            return None
        if result.intent == "other" or result.confidence < self._settings.llm_min_confidence:
            # Não vai para o cache: a dúvida de hoje pode ser um acerto na próxima vez.
            add_step("intent", t("trace.intent_model"), t("trace.intent.other"), status="skipped")
            return None

        decided_by("model")
        add_step("intent", t("trace.intent_model"), t(f"trace.intent.{result.intent}"))
        model = answer.provider.model
        found = Classification(result.intent, result.language, result.confidence, "model", model)
        self._cache.set(
            cache_key(text, locale, model),
            Classification(result.intent, result.language, result.confidence, "cache", model),
        )
        return found

    async def rewrite(
        self, reply: str, *, user_text: str, locale: Locale, known_names: Iterable[str] = ()
    ) -> Rewrite:
        """Põe uma frase cordial na frente de `reply`, que sai sempre igual, letra por letra.

        É para saudação, agradecimento, despedida e menu. Escolher a hora é de quem chama;
        aqui fica a rede: resposta com valor, decisão ou dado cadastral não vai ao modelo.
        """
        if not self._providers:
            return Rewrite(reply, "disabled")
        with use_locale(locale):
            return await self._rewrite(reply, user_text, locale, known_names)

    async def _rewrite(
        self, reply: str, user_text: str, locale: Locale, known_names: Iterable[str]
    ) -> Rewrite:
        label = t("trace.llm_rewrite")
        # Resposta que já cumprimenta não precisa de abertura, e duas saudações soam a robô.
        if _GREETING.match(normalize_text(reply)):
            return self._skip_rewrite(reply, label, "greeted")
        if states_facts(reply, locale):
            return self._skip_rewrite(reply, label, "facts")
        reason = self._blocked_by()
        if reason:
            return self._skip_rewrite(reply, label, reason)

        names = self._names(known_names)
        message = self._outbound(user_text, names)
        context = self._outbound(reply, names)
        # Turno que coleta ou devolve identidade não vai ao modelo nem mascarado: aqui a
        # abertura é enfeite, e a máscara é redução de risco, não garantia.
        if message.has_identity or not _COLLECTED_IDENTITY.isdisjoint(context.kinds):
            return self._skip_rewrite(reply, label, "identity")

        answer = await self._ask(
            label,
            OPENING_SYSTEM[locale],
            opening_input(message.text, context.text),
            lambda provider, system, user: provider.complete(system, user),
            timeout=self._settings.llm_humanize_timeout_seconds,
        )
        if answer is None:
            return Rewrite(reply, "unavailable")
        self._log_answer(label, answer, f"{message.text} | {context.text}")

        opening = str(answer.reply.content or "").strip().strip('"“”').strip()
        verdict = check_opening(opening, locale)
        if not verdict.passed:
            self._log_rejection(verdict)
            return Rewrite(reply, "rejected", verdict)
        first_sentence = re.split(r"[.!…]", normalize_text(opening))[0]
        if normalize_text(reply).startswith(first_sentence):
            # "No problem! No problem! Can I help...": cortesia repetida soa a robô.
            return self._skip_rewrite(reply, label, "greeted")
        add_step("guard", t("trace.guard"), t("trace.guard_passed"))
        separator = "\n\n" if "\n" in reply else " "
        if opening[-1] not in ".!…":
            opening = f"{opening.rstrip(',;:')}."
        return Rewrite(f"{opening}{separator}{reply}", "rewritten", verdict)

    # ------------------------------------------------------------------ chamada

    async def _ask(
        self,
        label: str,
        system: str,
        user: str,
        call: Callable[[Provider, str, str], Awaitable[ProviderReply]],
        *,
        timeout: float,
    ) -> _Answer | None:
        """Tenta os provedores em ordem, dentro do que resta do prazo do turno."""
        trace = current_trace()
        deadline = time.perf_counter() + self._time_left(trace)
        estimate = (len(system) + len(user)) // CHARS_PER_TOKEN + MAX_OUTPUT_TOKENS
        attempted = False

        for provider in self._providers:
            allowed = min(timeout, deadline - time.perf_counter())
            if allowed < MIN_CALL_SECONDS:
                self._skip(label, "deadline")
                return None
            breaker = self._breakers[provider.name]
            if not breaker.allow():
                continue
            if self._calls.hit() > 0:
                breaker.release()
                self._skip(label, "rate_limited")
                return None
            if not self._budget.reserve(estimate):
                breaker.release()
                self._skip(label, "budget_spent")
                return None

            attempted = True
            started = time.perf_counter()
            reply: ProviderReply | None = None
            try:
                reply = await asyncio.wait_for(call(provider, system, user), timeout=allowed)
            except TimeoutError:
                # A reserva fica: o provedor pode ter gerado, e cobrado, o que não chegou.
                name = _display_name(provider.model)
                self._fail(label, started, t("trace.llm_timeout", model=name))
                # Quem só recebeu o resto do prazo do turno não teve chance de responder.
                if allowed < timeout:
                    breaker.release()
                else:
                    breaker.record_failure()
            except asyncio.CancelledError:
                # O cliente desistiu da requisição; o provedor não tem culpa.
                breaker.release()
                raise
            except Exception as error:
                # Resposta de erro não é cobrada. Sem devolver a reserva, um provedor fora do ar
                # gastaria o orçamento do dia inteiro só com as sondas do disjuntor.
                self._budget.settle(estimate, 0)
                # Só o tipo: a mensagem de erro do SDK pode repetir o corpo enviado.
                name = _display_name(provider.model)
                detail = t("trace.llm_error", model=name, error=type(error).__name__)
                self._fail(label, started, detail)
                breaker.record_failure()
            finally:
                # No finally para a chamada que falhou ou foi cancelada também contar.
                elapsed = (time.perf_counter() - started) * 1000
                self._account(trace, provider, elapsed, reply)

            if reply is not None:
                breaker.record_success()
                # Provedor que não informa o uso não ganha chamada de graça.
                self._budget.settle(estimate, reply.total_tokens or estimate)
                return _Answer(provider, reply, elapsed)
        if not attempted:
            self._skip(label, "breaker_open")
        return None

    def _time_left(self, trace: TurnTrace | None) -> float:
        spent = trace.llm.ms / 1000 if trace else 0.0
        return self._settings.llm_turn_deadline_seconds - spent

    @staticmethod
    def _fail(label: str, started: float, detail: str) -> None:
        logger.warning("LLM call failed: %s", detail)
        add_step(
            "llm", label, detail, ms=(time.perf_counter() - started) * 1000, status="error"
        )

    @staticmethod
    def _account(
        trace: TurnTrace | None, provider: Provider, ms: float, reply: ProviderReply | None
    ) -> None:
        if trace is None:
            return
        usage = trace.llm
        usage.calls += 1
        usage.ms += ms
        usage.model = provider.model
        if reply is not None:
            usage.input_tokens += reply.input_tokens
            usage.output_tokens += reply.output_tokens
            usage.cost_usd += cost_usd(provider.model, reply)

    # ------------------------------------------------------------------ apoio

    def _cached(self, text: str, locale: Locale) -> Classification | None:
        # Procura por todos os modelos: a resposta que a reserva deu continua boa.
        for provider in self._providers:
            found = self._cache.get(cache_key(text, locale, provider.model))
            if found is not None:
                return found
        return None

    def _outbound(self, text: str, names: Iterable[str]) -> Redaction:
        """O que pode sair do processo: cortado e sem identidade.

        Corta duas vezes porque a retirada também aumenta o texto: "1" vira "[NUMBER_1]", e um
        único caractere de compatibilidade do Unicode pode virar dezoito.
        """
        limit = self._settings.llm_max_input_chars
        sent = redact(truncate(text, limit), names)
        return replace(sent, text=truncate(sent.text, limit))

    @staticmethod
    def _names(extra: Iterable[str]) -> tuple[str, ...]:
        trace = current_trace()
        return (*extra, *(trace.known_names if trace else ()))

    @staticmethod
    def _skip(label: str, reason: SkipReason) -> None:
        add_step("llm", label, t(f"trace.skipped.{reason}"), status="skipped")

    def _skip_rewrite(self, reply: str, label: str, reason: SkipReason) -> Rewrite:
        self._skip(label, reason)
        return Rewrite(reply, "skipped")

    @staticmethod
    def _log_answer(label: str, answer: _Answer, sent: str) -> None:
        line = " ".join(sent.split())
        excerpt = line if len(line) <= MAX_SENT_EXCERPT else f"{line[:MAX_SENT_EXCERPT]}…"
        detail = t(
            "trace.llm_sent",
            model=_display_name(answer.provider.model),
            input_tokens=answer.reply.input_tokens,
            output_tokens=answer.reply.output_tokens,
            sent=excerpt,
        )
        add_step("llm", label, detail, ms=answer.ms)

    @staticmethod
    def _log_rejection(verdict: GuardVerdict) -> None:
        rules = [violation.rule for violation in verdict.violations]
        logger.warning("Opening rejected by the guard: %s", ", ".join(rules))
        detail = "; ".join(
            f'{t(f"guard.rule.{violation.rule}")}: "{violation.excerpt}"'
            for violation in verdict.violations
        )
        add_step(
            "guard",
            t("trace.guard"),
            t("trace.guard_rejected", reasons=detail),
            status="rejected",
        )
