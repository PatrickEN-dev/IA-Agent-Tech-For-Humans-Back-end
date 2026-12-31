"""Contagem de tentativas de autenticação por CPF, compartilhada entre chat e endpoint.

A contagem é por CPF, e não por sessão: abrir uma aba nova não dá tentativas novas a quem está
chutando a data de nascimento de alguém.

A exceção são os clientes do seed na demonstração, cujo CPF e data são públicos. Ali não há segredo a
proteger, e uma contagem única deixaria um visitante trancar a Maria para todos os outros:
quem chama informa o visitante e cada um tem a sua.

O estado vive em memória de propósito. É um freio contra força bruta em um processo único, não
um controle distribuído, e um reinício zera a contagem. Com mais de um processo isto iria para
o banco ou para um Redis.
"""

import logging
import math
import time
from dataclasses import dataclass, field

from src.config import get_settings
from src.country.document import document_key, mask_document

logger = logging.getLogger(__name__)


def _key(cpf: str, visitor: str | None) -> str:
    # Um texto sem dígito nenhum é a própria chave. Com a chave vazia, três pedidos com lixo
    # trancavam qualquer outro pedido com lixo.
    digits = document_key(cpf) or cpf
    return digits if visitor is None else f"{digits}@{visitor}"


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

    def _failures(self, key: str) -> int:
        """Só lê. Consultar um CPF não pode criar registro, senão perguntar enche a memória."""
        record = self._records.get(key)
        return 0 if record is None or self._expired(record) else record.failures

    def is_locked(self, cpf: str, visitor: str | None = None) -> bool:
        return self._failures(_key(cpf, visitor)) >= self._max_attempts

    def remaining(self, cpf: str, visitor: str | None = None) -> int:
        return max(0, self._max_attempts - self._failures(_key(cpf, visitor)))

    def seconds_locked(self, cpf: str, visitor: str | None = None) -> int:
        """Quanto falta para o bloqueio vencer, em segundos inteiros. Zero se não há bloqueio."""
        record = self._records.get(_key(cpf, visitor))
        if record is None or not self.is_locked(cpf, visitor):
            return 0
        window = get_settings().auth_lockout_minutes * 60
        return max(1, math.ceil(record.last_failure + window - time.monotonic()))

    def try_reserve(self, cpf: str, visitor: str | None = None) -> bool:
        """Gasta uma tentativa antes de comparar a credencial. Falso se já está bloqueado.

        Quem acerta chama `reset` e recebe tudo de volta.
        """
        if self.is_locked(cpf, visitor):
            return False
        self._purge_expired()
        key = _key(cpf, visitor)
        self._records[key] = AttemptRecord(self._failures(key) + 1, time.monotonic())
        return True

    def register_failure(self, cpf: str) -> int:
        """Registra uma falha e devolve quantas tentativas ainda restam."""
        self.try_reserve(cpf)
        remaining = self.remaining(cpf)
        if remaining == 0:
            logger.warning("CPF %s bloqueado por excesso de tentativas", mask_document(cpf))
        return remaining

    def reset(self, cpf: str, visitor: str | None = None) -> None:
        self._records.pop(_key(cpf, visitor), None)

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
