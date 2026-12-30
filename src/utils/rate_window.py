"""Janela deslizante de eventos por chave: quantos couberam no último minuto.

Vinte linhas em vez de uma biblioteca porque a janela móvel da que usávamos guarda para sempre
a chave de cada endereço que já passou, e porque o mesmo contador serve ao HTTP (por visitante)
e ao gateway do modelo (um só para todos). O relógio é injetado: nenhum teste espera um minuto.

O estado vive em memória. Para um processo único é o que basta; com mais de um, a contagem
iria para um Redis, senão cada processo daria o limite inteiro ao mesmo visitante.
"""

import re
import time
from collections import OrderedDict, deque
from collections.abc import Callable
from functools import lru_cache

_RULE = re.compile(r"([1-9]\d*)/(second|minute|hour|day)")
_SECONDS = {"second": 1, "minute": 60, "hour": 3600, "day": 86_400}
# Teto de chaves lembradas. Passando dele sai a parada há mais tempo, e não a memória do processo.
MAX_KEYS = 10_000


@lru_cache
def parse_rule(rule: str) -> tuple[int, int]:
    """Lê "60/minute" como (60, 60). Regra ilegível impede o boot, em vez de virar "sem limite"."""
    match = _RULE.fullmatch(rule.strip())
    if match is None:
        raise ValueError(f"Limite invalido: {rule!r}. Use, por exemplo, 60/minute.")
    return int(match[1]), _SECONDS[match[2]]


class RateWindow:
    def __init__(
        self,
        limit: int,
        seconds: float,
        *,
        clock: Callable[[], float] = time.monotonic,
        max_keys: int = MAX_KEYS,
    ) -> None:
        self._limit = limit
        self._seconds = seconds
        self._clock = clock
        self._max_keys = max_keys
        self._events: OrderedDict[str, deque[float]] = OrderedDict()

    def wait(self, key: str = "") -> float:
        """Quantos segundos faltam para caber mais um. Zero: cabe agora. Não conta nada."""
        if self._limit <= 0:
            # Limite zero é "nenhum", e nunca vai caber: não há evento antigo para esperar sair.
            return self._seconds
        events = self._events.get(key)
        if events is None:
            return 0.0
        now = self._clock()
        while events and events[0] <= now - self._seconds:
            events.popleft()
        if len(events) < self._limit:
            return 0.0
        return events[0] + self._seconds - now

    def hit(self, key: str = "") -> float:
        """Conta um evento e devolve zero, ou devolve a espera sem contar.

        Recusa não conta de propósito: quem insiste não empurra o próprio desbloqueio.
        """
        wait = self.wait(key)
        if wait > 0:
            return wait
        self._events.setdefault(key, deque()).append(self._clock())
        self._events.move_to_end(key)
        while len(self._events) > self._max_keys:
            self._events.popitem(last=False)
        return 0.0
