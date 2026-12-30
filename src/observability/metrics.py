"""Resumo dos últimos turnos, para a página pública e para o /health.

Guarda-se de cada turno só o que entra em uma conta. Texto, nome e detalhe dos passos ficam
no trace, que vai embora com a resposta: métrica não é lugar para conversa de cliente.

Vive em memória e zera no restart. Por isso `turns` acompanha todo número: "2 de 14 desde
que o servidor acordou" é honesto; "14%" sozinho não é.
"""

import math
import threading
import time
from collections import Counter, deque
from collections.abc import Callable, Generator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

from src.i18n import Locale
from src.observability.trace import TurnTrace, start_trace

WINDOW = 500


@dataclass(frozen=True)
class _Sample:
    decided_by: str
    total_ms: float
    llm_calls: int
    llm_cost_usd: float
    guard_passed: int
    guard_rejected: int


def percentile(values: Sequence[float], fraction: float) -> float:
    """Posto mais próximo: com poucos turnos, devolve um tempo que de fato aconteceu."""
    if not values:
        return 0.0
    ordered = sorted(values)
    return ordered[max(0, math.ceil(fraction * len(ordered)) - 1)]


class MetricsStore:
    def __init__(
        self, window: int = WINDOW, *, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._clock = clock
        self._started = clock()
        self._window = window
        self._samples: deque[_Sample] = deque(maxlen=window)
        # Rotas síncronas do FastAPI rodam em outra thread; iterar um deque que cresce falha.
        self._lock = threading.Lock()
        self._turns = 0
        self._llm_turns = 0
        self._turn_ms = 0.0
        self._llm_ms = 0.0

    def record(self, trace: TurnTrace) -> None:
        verdicts = Counter(step.status for step in trace.steps if step.kind == "guard")
        sample = _Sample(
            decided_by=trace.decided_by,
            total_ms=trace.total_ms,
            llm_calls=trace.llm.calls,
            llm_cost_usd=trace.llm.cost_usd,
            guard_passed=verdicts["ok"],
            guard_rejected=verdicts["rejected"],
        )
        with self._lock:
            self._samples.append(sample)
            self._turns += 1
            self._turn_ms += trace.total_ms
            if trace.llm.calls:
                self._llm_turns += 1
                self._llm_ms += trace.llm.ms

    def snapshot(
        self, llm_status: Mapping[str, Any], *, version: str, commit: str | None = None
    ) -> dict[str, Any]:
        """O `Metrics` do contrato HTTP. `llm_status` é o `LLMGateway.status()`."""
        with self._lock:
            samples = list(self._samples)
        times = [sample.total_ms for sample in samples]
        return {
            "window": self._window,
            "turns": len(samples),
            "decided_by": dict(Counter(sample.decided_by for sample in samples)),
            "p50_ms": round(percentile(times, 0.50), 1),
            "p95_ms": round(percentile(times, 0.95), 1),
            "llm_calls": sum(sample.llm_calls for sample in samples),
            "llm_cost_usd": round(sum(sample.llm_cost_usd for sample in samples), 8),
            "guard": {
                "passed": sum(sample.guard_passed for sample in samples),
                "rejected": sum(sample.guard_rejected for sample in samples),
            },
            "uptime_s": round(self._clock() - self._started),
            "version": version,
            "commit": commit,
            "model": llm_status["model"],
            "breaker": llm_status["breaker"],
        }

    def totals(self) -> dict[str, Any]:
        """Acumulado desde o boot, e não só da janela: é o que o /health mostra."""
        with self._lock:
            turns, llm_turns = self._turns, self._llm_turns
            return {
                "turns_total": turns,
                "llm_turns_total": llm_turns,
                "llm_turn_ratio": round(llm_turns / turns, 4) if turns else 0.0,
                "avg_turn_ms": round(self._turn_ms / turns, 1) if turns else 0.0,
                "avg_llm_ms": round(self._llm_ms / llm_turns, 1) if llm_turns else 0.0,
            }

    def reset(self) -> None:
        with self._lock:
            self._samples.clear()
            self._turns = self._llm_turns = 0
            self._turn_ms = self._llm_ms = 0.0


metrics = MetricsStore()


@contextmanager
def measure_turn(*, request_id: str, locale: Locale) -> Generator[TurnTrace, None, None]:
    """Abre o trace do turno e o conta ao fechar, inclusive quando o turno falha."""
    with start_trace(request_id=request_id, locale=locale) as trace:
        try:
            yield trace
        finally:
            trace.close()
            metrics.record(trace)
