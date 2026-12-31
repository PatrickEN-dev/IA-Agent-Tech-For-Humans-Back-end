"""O login, que três caminhos fazem: o chat, o cadastro e o botão de persona.

Os três precisam da mesma ordem, e errar a ordem é um furo: primeiro a sessão esquece quem estava
nela, depois troca de id, e só então recebe o cliente, já na cópia particular.
"""

import secrets
from datetime import date

from src.conversation.session import Session, SessionStore
from src.country import set_country
from src.i18n import t
from src.models.domain import Client
from src.services.auth_service import AuthService
from src.services.sandbox_service import SandboxService
from src.utils.exceptions import PersonaNotFound
from src.utils.formatting import format_date, format_money


def greeting(client: Client) -> str:
    """A saudação de quem entra, pelo documento ou como cliente de demonstração."""
    return t("auth.success", name=client.first_name, limit=format_money(client.limite_atual))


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

        Uma tela que nunca informou o país escreve "R$" na frente de qualquer valor. Para ela a conta
        de outro país não existe, por nenhum dos três caminhos.
        """
        if client.country != session.country and not session.sends_country:
            raise PersonaNotFound()
        if session.signed_in:
            await self.sign_out(session)
        self._store.rotate(session)
        own = await self._sandboxes.private_copy(client, session.id)
        self._adopt(session, own)
        return own

    async def reset(self, session: Session) -> Client:
        """Recomeça a demonstração com uma cópia nova da mesma persona."""
        own = await self._sandboxes.reset(session.id)
        session.start_over()
        self._adopt(session, own)
        return own

    async def sign_out(self, session: Session) -> None:
        """Esquece o cliente e apaga a cópia dele, se era uma."""
        if session.sandboxed:
            await self._sandboxes.delete_by_session(session.id)
        session.start_over()

    async def sign_out_everywhere(self, session: Session) -> None:
        """Depois de apagar a conta: a outra aba do mesmo cliente não pode seguir dentro dela.

        As outras saem do ar sem esperar a vez. Pedir a trava de uma sessão com a de outra na mão
        travaria as duas quando elas apagam a conta ao mesmo tempo.
        """
        cpf = session.cpf
        await self.sign_out(session)
        for other in self._store.of_customer(cpf) if cpf else ():
            self._store.remove(other)
            other.answers.clear()

    def _adopt(self, session: Session, client: Client) -> None:
        # Daqui em diante vale o país da conta, inclusive no resto deste turno.
        session.country = client.country
        set_country(client.country)
        born = date.fromisoformat(client.data_nascimento)
        written = (client.data_nascimento, *(format_date(born, code) for code in ("pt-BR", "en")))
        session.identify(client.cpf, client.nome, written, account=client.visitor_account)
        session.token_id = secrets.token_urlsafe(16)
        session.new_token = self._auth.create_token(client.cpf, token_id=session.token_id)
        self._store.mark_signed_in(session)
