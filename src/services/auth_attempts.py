"""Contagem de tentativas de autenticação por CPF, compartilhada entre chat e endpoint.

A contagem é por CPF, e não por sessão: abrir uma aba nova não dá tentativas novas a quem está
chutando a data de nascimento de alguém.

O estado vive em memória de propósito. É um freio contra força bruta em um processo único, não
um controle distribuído, e um reinício zera a contagem. Com mais de um processo isto iria para
o banco ou para um Redis.
"""

import logging
import time
from dataclasses import dataclass, field

from src.config import get_settings
from src.utils.cpf import mask_cpf, strip_cpf

logger = logging.getLogger(__name__)

# De quanto em quanto tempo os registros vencidos são descartados.
_PURGE_INTERVAL_SECONDS = 60.0


@dataclass
class AttemptRecord:
    failures: int = 0
    last_failure: float = 0.0


@dataclass
class AuthAttemptTracker:
    """Janela deslizante de falhas por CPF.

    O bloqueio expira depois de `auth_lockout_minutes`: sem isso, três erros
    (inclusive de terceiros) trancariam o CPF até o processo reiniciar.
    """

    _records: dict[str, AttemptRecord] = field(default_factory=dict)
    _last_purge: float = 0.0

    @property
    def _max_attempts(self) -> int:
        return get_settings().max_auth_attempts

    def _expired(self, record: AttemptRecord) -> bool:
        window = get_settings().auth_lockout_minutes * 60
        return time.monotonic() - record.last_failure > window

    def _failures(self, cpf: str) -> int:
        """Só lê. Consultar um CPF não pode criar registro, senão perguntar enche a memória."""
        record = self._records.get(strip_cpf(cpf))
        return 0 if record is None or self._expired(record) else record.failures

    def is_locked(self, cpf: str) -> bool:
        return self._failures(cpf) >= self._max_attempts

    def remaining(self, cpf: str) -> int:
        return max(0, self._max_attempts - self._failures(cpf))

    def try_reserve(self, cpf: str) -> bool:
        """Gasta uma tentativa antes de conferir a credencial. Falso se já está bloqueado.

        Contar só depois da resposta do banco deixava trinta palpites simultâneos passarem
        juntos pela conferência do bloqueio. Quem acerta chama `reset` e recebe tudo de volta.
        """
        if self.is_locked(cpf):
            return False
        self._purge_expired()
        key = strip_cpf(cpf)
        self._records[key] = AttemptRecord(self._failures(key) + 1, time.monotonic())
        return True

    def release(self, cpf: str) -> None:
        """Devolve uma tentativa que não chegou a ser conferida, como em uma queda do banco."""
        record = self._records.get(strip_cpf(cpf))
        if record is not None and record.failures > 0:
            record.failures -= 1

    def register_failure(self, cpf: str) -> int:
        """Registra uma falha e devolve quantas tentativas ainda restam."""
        self.try_reserve(cpf)
        remaining = self.remaining(cpf)
        if remaining == 0:
            logger.warning("CPF %s bloqueado por excesso de tentativas", mask_cpf(cpf))
        return remaining

    def reset(self, cpf: str) -> None:
        self._records.pop(strip_cpf(cpf), None)

    def reset_all(self) -> None:
        """Usado pela fixture de testes: todos os testes autenticam com o mesmo CPF."""
        self._records.clear()

    def _purge_expired(self) -> None:
        now = time.monotonic()
        if now - self._last_purge < _PURGE_INTERVAL_SECONDS:
            return
        self._last_purge = now
        for key in [key for key, record in self._records.items() if self._expired(record)]:
            del self._records[key]


# Instância compartilhada por todos os canais de autenticação.
auth_attempt_tracker = AuthAttemptTracker()
