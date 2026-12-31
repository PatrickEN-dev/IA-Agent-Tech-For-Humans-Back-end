"""Uma cópia privada do cliente de demonstração para cada visitante.

As quatro personas eram linhas compartilhadas: o primeiro visitante aprovava o aumento da
Maria e o segundo já não via a recusa que o cartão dela promete. Agora a persona é um molde e
cada sessão trabalha em um clone com CPF próprio, apagado no fim.

Vale para todo cliente do seed, e não só para as quatro: a lista inteira é pública, e dois
visitantes que digitassem o mesmo CPF dela leriam as decisões um do outro.

A sessão entra no banco só como hash: o id dela é a credencial do visitante, e um vazamento do
banco não pode entregar conversas abertas.
"""

import hashlib
import logging
from dataclasses import replace
from datetime import datetime, timedelta

from src.config import Settings, get_settings
from src.country.document import mask_document, new_document
from src.db.repositories import (
    SANDBOX_ORIGIN,
    ClientAlreadyExists,
    ClientRepository,
    SandboxRepository,
)
from src.models.domain import Client
from src.utils import clock
from src.utils.exceptions import ConcurrentUpdate, PersonaNotFound, SandboxNotFound

logger = logging.getLogger(__name__)

_MAX_TRIES = 10


def sandbox_key(session_id: str) -> str:
    return hashlib.sha256(session_id.encode()).hexdigest()


class SandboxService:
    def __init__(
        self,
        client_repository: ClientRepository | None = None,
        sandbox_repository: SandboxRepository | None = None,
        settings: Settings | None = None,
    ) -> None:
        self._settings = settings or get_settings()
        self._clients = client_repository or ClientRepository()
        self._sandboxes = sandbox_repository or SandboxRepository()

    async def create(self, persona_cpf: str, session_id: str) -> Client:
        """Clona um cliente do seed para esta sessão, no lugar da cópia que ela já tivesse."""
        persona = await self._clients.get_by_cpf(persona_cpf)
        if persona is None or not persona.is_from_seed:
            raise PersonaNotFound()

        key = sandbox_key(session_id)
        for _ in range(_MAX_TRIES):
            clone = replace(
                persona,
                cpf=new_document(persona.country),
                origem=SANDBOX_ORIGIN,
                is_demo_persona=False,
                persona_cpf=persona.cpf,
                version=0,
            )
            try:
                created = await self._sandboxes.replace(clone, key=key, expires_at=self._expiry())
            except ClientAlreadyExists:
                # Documento sorteado repetido, ou dois cliques no mesmo cartão ao mesmo tempo.
                continue
            await self._sandboxes.purge(keep_newest=self._settings.sandbox_max_live)
            logger.info("Copia da persona criada: %s", mask_document(created.cpf))
            return created
        raise ConcurrentUpdate()

    async def private_copy(self, client: Client, session_id: str) -> Client:
        """O cliente em que esta sessão pode escrever.

        Quem digita o CPF e a data de um cliente do seed também cai em uma cópia; uma conta criada
        pelo visitante já é só dele. Fora da demonstração não há molde: o cliente é ele mesmo, e o
        que ele muda precisa ficar.
        """
        if not (self._settings.demo_mode and client.is_from_seed):
            return client
        return await self.create(client.cpf, session_id)

    async def reset(self, session_id: str) -> Client:
        """Recomeça a demonstração: a cópia volta a ser igual à persona, sem histórico."""
        current = await self._sandboxes.get(sandbox_key(session_id))
        if current is None or current.persona_cpf is None:
            raise SandboxNotFound()
        return await self.create(current.persona_cpf, session_id)

    async def touch(self, session_id: str) -> bool:
        """Adia o vencimento enquanto a conversa está viva."""
        return await self._sandboxes.touch(sandbox_key(session_id), self._expiry())

    async def delete_by_session(self, session_id: str) -> bool:
        """Apaga a cópia e tudo o que foi decidido nela."""
        return await self._sandboxes.delete(sandbox_key(session_id))

    async def purge_expired(self) -> int:
        removed = await self._sandboxes.purge(keep_newest=self._settings.sandbox_max_live)
        if removed:
            logger.info("Copias de persona removidas: %s", removed)
        return removed

    def _expiry(self) -> datetime:
        return clock.now_utc() + timedelta(minutes=self._settings.sandbox_ttl_minutes)
