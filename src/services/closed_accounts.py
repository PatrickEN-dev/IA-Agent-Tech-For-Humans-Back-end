"""Os CPFs de contas apagadas há pouco, que por enquanto não abrem conta nova.

A sessão e o JWT guardam o CPF, e não a conta. Se o número voltasse a valer na hora, uma aba
esquecida ou um token da conta apagada entraria na de quem se cadastrasse com ele em seguida, e
leria o nome e o e-mail de outra pessoa. O CPF volta quando a última credencial antiga venceu.

Fica em memória, como as sessões que ele espera vencer.
"""

import time
from collections.abc import Callable

from src.config import get_settings
from src.country.document import document_key


class ClosedAccounts:
    def __init__(self, *, now: Callable[[], float] = time.monotonic) -> None:
        self._now = now
        self._closed_at: dict[str, float] = {}

    def add(self, cpf: str) -> None:
        self._closed_at = {known: at for known, at in self._closed_at.items() if self._waits(at)}
        self._closed_at[document_key(cpf)] = self._now()

    def __contains__(self, cpf: str) -> bool:
        closed_at = self._closed_at.get(document_key(cpf))
        return closed_at is not None and self._waits(closed_at)

    def _waits(self, closed_at: float) -> bool:
        settings = get_settings()
        longest = max(settings.session_max_minutes, settings.jwt_expiration_minutes)
        return self._now() - closed_at <= longest * 60


# Uma só para o processo: quem apaga a conta e quem abre outra precisam ver a mesma lista.
closed_accounts = ClosedAccounts()
