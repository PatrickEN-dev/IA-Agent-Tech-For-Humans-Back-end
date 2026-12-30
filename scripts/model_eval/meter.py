"""O provedor de verdade com um taxímetro na frente.

Fica no lugar do provedor, e não em volta do gateway, porque é o único ponto por onde toda chamada
passa, venha ela de uma frase solta ou de uma conversa inteira.
"""

import asyncio
import json
import math
import time
from collections.abc import Awaitable, Callable
from typing import Any

import src.llm.gateway as gateway
from model_eval.journal import Journal

# Falhas seguidas que encerram a medição. Chave errada e provedor fora do ar são o mesmo caso aqui:
# insistir só enche o relatório de "não respondeu".
MAX_FAILURES_IN_A_ROW = 10


class Stopped(Exception):
    """A medição parou antes do fim, e o texto diz a quem rodou o que fazer."""


def percentile(values: list[float], share: float) -> float | None:
    """Pelo posto mais próximo: devolve sempre um tempo que aconteceu."""
    if not values:
        return None
    return sorted(values)[max(0, math.ceil(share * len(values)) - 1)]


class Meter:
    def __init__(self, provider: Any, journal: Journal, max_usd: float) -> None:
        self.name: str = provider.name
        self.model: str = provider.model
        self.labels: list[str] = []
        self.openings: list[str] = []
        self.stop: Stopped | None = None
        self._provider = provider
        self._journal = journal
        self._max_usd = max_usd
        self._reserved = 0.0
        self._failures = 0
        if self._most(1) <= 0:
            raise Stopped(
                f"Não há preço para o modelo {self.model}, e sem preço o teto de gasto não vale. "
                "Inclua o modelo em MODELS, em src/llm/providers.py."
            )

    # ------------------------------------------------------------------ o que o gateway chama

    async def structured(self, system: str, user: str, schema: dict[str, Any]) -> Any:
        self.labels.append(f"{system}\n{user}")
        size = len(system) + len(user) + len(json.dumps(schema))
        return await self._measure(size, lambda: self._provider.structured(system, user, schema))

    async def complete(self, system: str, user: str) -> Any:
        self.openings.append(f"{system}\n{user}")
        size = len(system) + len(user)
        return await self._measure(size, lambda: self._provider.complete(system, user))

    def warmup(self) -> None:
        self._provider.warmup()

    # ------------------------------------------------------------------ a conta

    @property
    def spent(self) -> float:
        """Soma também o que foi gasto antes de uma interrupção: o teto é do relatório inteiro."""
        return math.fsum(call["usd"] for call in self._journal.calls)

    def _most(self, chars: int) -> float:
        """O máximo que uma chamada deste tamanho pode custar."""
        tokens = chars // gateway.CHARS_PER_TOKEN + 1
        largest = gateway.ProviderReply(None, tokens, 0, gateway.MAX_OUTPUT_TOKENS)
        return gateway.cost_usd(self.model, largest)

    async def _measure(self, size: int, call: Callable[[], Awaitable[Any]]) -> Any:
        most = self._most(size)
        # Reservar antes de chamar: com várias chamadas ao mesmo tempo, todas veriam o mesmo saldo.
        if self.stop is None and self.spent + self._reserved + most > self._max_usd:
            self.stop = Stopped(
                f"Teto de US$ {self._max_usd:g} atingido (gasto até aqui: US$ {self.spent:.4f})."
            )
        if self.stop:
            raise self.stop
        self._reserved += most
        started = time.perf_counter()
        try:
            reply = await call()
        except asyncio.CancelledError:
            # O prazo do gateway venceu. O provedor pode ter cobrado, então conta o máximo.
            self._record(started, "timeout", usd=most)
            raise
        except Exception as error:
            # Só o tipo: a mensagem do SDK pode repetir o corpo enviado, ou parte da chave.
            self._record(started, type(error).__name__, usd=0.0)
            raise
        finally:
            self._reserved -= most
        tokens = (reply.input_tokens, reply.cached_input_tokens, reply.output_tokens)
        # Provedor que não informa o uso não ganha chamada de graça.
        usd = gateway.cost_usd(self.model, reply) if any(tokens) else most
        self._record(started, None, usd=usd, tokens=tokens)
        return reply

    def _record(
        self, started: float, error: str | None, *, usd: float, tokens: tuple[int, int, int] = (0, 0, 0)
    ) -> None:
        self._journal.add_call(
            {
                "ms": round((time.perf_counter() - started) * 1000, 1),
                "error": error,
                "usd": usd,
                "input": tokens[0],
                "cached": tokens[1],
                "output": tokens[2],
            }
        )
        self._failures = self._failures + 1 if error else 0
        if self._failures >= MAX_FAILURES_IN_A_ROW and self.stop is None:
            self.stop = Stopped(
                f"O provedor falhou {self._failures} vezes seguidas; a última foi {error}. "
                "Confira a chave, o saldo da conta e se o serviço está no ar."
            )

    def totals(self) -> dict[str, Any]:
        calls = self._journal.calls
        # Quem estourou o prazo entra com o tempo que esperou. Sem ele, o p95 ficaria melhor
        # quanto pior fosse o provedor.
        waits = [call["ms"] for call in calls if call["error"] in (None, "timeout")]
        return {
            "calls": len(calls),
            "timed_out_calls": sum(call["error"] == "timeout" for call in calls),
            "failed_calls": sum(call["error"] not in (None, "timeout") for call in calls),
            "input_tokens": sum(call["input"] for call in calls),
            "cached_input_tokens": sum(call["cached"] for call in calls),
            "output_tokens": sum(call["output"] for call in calls),
            "cost_usd": round(self.spent, 6),
            "latency_ms": {"p50": percentile(waits, 0.50), "p95": percentile(waits, 0.95)},
        }
