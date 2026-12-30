"""O login, que três caminhos fazem: o chat, o cadastro e o botão de persona.

Os três precisam da mesma ordem, e errar a ordem é um furo: primeiro a sessão esquece quem estava
nela, depois troca de id, e só então recebe o cliente, já na cópia particular.
"""

from datetime import date

from src.conversation.session import Session, SessionStore
from src.models.domain import Client
from src.services.auth_service import AuthService
from src.services.sandbox_service import SandboxService
from src.utils.formatting import format_date


class SignIn:
    def __init__(
        self, store: SessionStore, sandboxes: SandboxService, auth_service: AuthService
    ) -> None:
        self._store = store
        self._sandboxes = sandboxes
        self._auth = auth_service

    async def __call__(self, session: Session, client: Client) -> Client:
        """Identifica o cliente nesta sessão e devolve a linha em que ele pode escrever.

        Quem chama já conferiu a credencial. Use o cliente devolvido: o CPF da cópia de uma
        persona é outro. O motor completa a resposta com o pedido que ficou esperando ou o menu.
        """
        if session.signed_in:
            await self.sign_out(session)
        self._store.rotate(session)
        own = await self._sandboxes.private_copy(client, session.id)
        self._adopt(session, own, sandboxed=own.cpf != client.cpf)
        return own

    async def reset(self, session: Session) -> Client:
        """Recomeça a demonstração com uma cópia nova da mesma persona."""
        own = await self._sandboxes.reset(session.id)
        session.start_over()
        self._adopt(session, own, sandboxed=True)
        return own

    async def sign_out(self, session: Session) -> None:
        """Esquece o cliente e apaga a cópia dele, se era uma."""
        if session.sandboxed:
            await self._sandboxes.delete_by_session(session.id)
        session.start_over()

    def _adopt(self, session: Session, client: Client, *, sandboxed: bool) -> None:
        born = date.fromisoformat(client.data_nascimento)
        written = (client.data_nascimento, *(format_date(born, code) for code in ("pt-BR", "en")))
        session.identify(client.cpf, client.nome, written)
        session.sandboxed = sandboxed
        session.new_token = self._auth.create_token(client.cpf)
        self._store.mark_signed_in(session)
