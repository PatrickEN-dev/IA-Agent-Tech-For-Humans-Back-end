"""O registro de como um turno foi decidido.

O trace do turno vive em um `ContextVar`: qualquer camada acrescenta um passo com
`add_step` sem receber o trace por parâmetro, e cada task do asyncio enxerga só o seu. Antes
o orquestrador subtraía contadores globais antes e depois do turno, e dois clientes ao mesmo
tempo pagavam a chamada um do outro.

Fora de um turno (scripts, testes de unidade) não há trace e as funções não fazem nada.

O detalhe de cada passo é mascarado na entrada, não na saída: o que não foi guardado não
vaza por um endpoint novo que esqueceu de mascarar.
"""

import time
from collections.abc import Generator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any, Literal

from src.i18n import Locale
from src.llm.redaction import mask_identity

StepKind = Literal["intent", "transition", "policy", "tool", "llm", "guard"]
StepStatus = Literal["ok", "skipped", "rejected", "error"]
DecidedBy = Literal["rule", "model", "cache", "state", "button", "persona"]

MAX_DETAIL_CHARS = 400


@dataclass(frozen=True)
class TraceStep:
    kind: StepKind
    label: str
    detail: str
    ms: float | None
    status: StepStatus

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "label": self.label,
            "detail": self.detail,
            "ms": None if self.ms is None else round(self.ms, 1),
            "status": self.status,
        }


@dataclass
class LLMUsage:
    """Uso do modelo no turno. Tentativa que falhou também conta: ela custou espera."""

    calls: int = 0
    model: str | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    # Tempo somado de espera pelo modelo; é dele que sai o prazo que resta no turno.
    ms: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "calls": self.calls,
            "model": self.model,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cost_usd": round(self.cost_usd, 8),
        }


@dataclass
class TurnTrace:
    request_id: str
    locale: Locale
    # Sem classificação nenhuma, quem decidiu foi o ponto em que a conversa estava.
    decided_by: DecidedBy = "state"
    policy_version: str | None = None
    total_ms: float = 0.0
    steps: list[TraceStep] = field(default_factory=list)
    llm: LLMUsage = field(default_factory=LLMUsage)
    # Nomes a esconder neste turno. Não sai em `to_dict`.
    known_names: tuple[str, ...] = field(default=(), repr=False)
    _started: float = field(default_factory=time.perf_counter, repr=False)

    def close(self) -> None:
        self.total_ms = (time.perf_counter() - self._started) * 1000

    def add_step(
        self,
        kind: StepKind,
        label: str,
        detail: str = "",
        *,
        ms: float | None = None,
        status: StepStatus = "ok",
    ) -> None:
        masked = mask_identity(detail, self.known_names)
        if len(masked) > MAX_DETAIL_CHARS:
            masked = f"{masked[: MAX_DETAIL_CHARS - 1]}…"
        self.steps.append(TraceStep(kind, label, masked, ms, status))

    def to_dict(self) -> dict[str, Any]:
        """O `TurnTrace` do contrato HTTP."""
        return {
            "request_id": self.request_id,
            "locale": self.locale,
            "total_ms": round(self.total_ms, 1),
            "decided_by": self.decided_by,
            "steps": [step.to_dict() for step in self.steps],
            "llm": self.llm.to_dict(),
            "policy_version": self.policy_version,
        }


_current: ContextVar[TurnTrace | None] = ContextVar("turn_trace", default=None)


@contextmanager
def start_trace(*, request_id: str, locale: Locale) -> Generator[TurnTrace, None, None]:
    """Abre o trace do turno. O tempo total é fechado mesmo quando o turno falha."""
    trace = TurnTrace(request_id=request_id, locale=locale)
    token = _current.set(trace)
    try:
        yield trace
    finally:
        trace.close()
        _current.reset(token)


def current_trace() -> TurnTrace | None:
    return _current.get()


def add_step(
    kind: StepKind,
    label: str,
    detail: str = "",
    *,
    ms: float | None = None,
    status: StepStatus = "ok",
) -> None:
    trace = _current.get()
    if trace is not None:
        trace.add_step(kind, label, detail, ms=ms, status=status)


def decided_by(source: DecidedBy) -> None:
    trace = _current.get()
    if trace is not None:
        trace.decided_by = source


def identify(*names: str | None) -> None:
    """Avisa que estes nomes pertencem ao cliente: somem dos detalhes e do que vai ao modelo."""
    trace = _current.get()
    if trace is not None:
        trace.known_names += tuple(name for name in names if name)
