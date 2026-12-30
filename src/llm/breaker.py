"""Os dois motivos para não ligar para o modelo agora: ele está fora do ar, ou já custou demais.

Nenhum dos dois derruba a conversa. Sem modelo o assistente continua com regras e textos
prontos, que é como ele funciona sem chave; por isso desistir cedo é barato e insistir não.

O estado vive em memória e zera quando o processo dorme. Para uma instância única é o que
basta; com várias, orçamento e disjuntor iriam para um Redis.
"""

import time
from collections.abc import Callable
from datetime import UTC, date, datetime
from typing import Literal

BreakerState = Literal["closed", "open", "half_open"]


class CircuitBreaker:
    """Abre depois de N falhas seguidas e testa de novo, com uma chamada só, após a pausa.

    Sem ele, um provedor pendurado custa o tempo limite inteiro em todo turno de todo
    cliente até alguém reparar.
    """

    def __init__(
        self,
        *,
        failure_threshold: int = 3,
        cooldown_seconds: float = 30.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._threshold = failure_threshold
        self._cooldown = cooldown_seconds
        self._clock = clock
        self._failures = 0
        self._opened_at: float | None = None
        self._probing = False

    @property
    def state(self) -> BreakerState:
        if self._opened_at is None:
            return "closed"
        if self._clock() - self._opened_at >= self._cooldown:
            return "half_open"
        return "open"

    def allow(self) -> bool:
        """Pode chamar? Em `half_open`, só o primeiro que perguntar leva a sonda."""
        state = self.state
        if state == "half_open" and not self._probing:
            self._probing = True
            return True
        return state == "closed"

    def record_success(self) -> None:
        self._failures = 0
        self._opened_at = None
        self._probing = False

    def record_failure(self) -> None:
        self._failures += 1
        # Uma sonda que falha reabre na hora: ela já era a segunda chance.
        if self._probing or self._failures >= self._threshold:
            self._opened_at = self._clock()
        self._probing = False

    def release(self) -> None:
        """A chamada foi abandonada por quem pediu: não diz nada sobre o provedor."""
        self._probing = False


def _utc_today() -> date:
    return datetime.now(UTC).date()


class DailyBudget:
    """Teto de tokens por dia (UTC), reservado antes da chamada e acertado depois.

    Reservar antes importa: dez turnos simultâneos veriam o mesmo saldo e passariam todos.
    Chamada que estoura o tempo mantém a reserva, porque o provedor pode ter cobrado; a que
    volta com erro a devolve.
    """

    def __init__(self, limit: int, *, today: Callable[[], date] = _utc_today) -> None:
        self.limit = limit
        self._today = today
        self._day = today()
        self._spent = 0

    @property
    def spent(self) -> int:
        self._roll_over()
        return self._spent

    @property
    def exhausted(self) -> bool:
        return self.spent >= self.limit

    def reserve(self, tokens: int) -> bool:
        if self.exhausted:
            return False
        self._spent += tokens
        return True

    def settle(self, reserved: int, actual: int) -> None:
        self._roll_over()
        self._spent = max(0, self._spent + actual - reserved)

    def _roll_over(self) -> None:
        today = self._today()
        if today != self._day:
            self._day = today
            self._spent = 0
