"""Visitantes de teste: cada um com a sua sessão, a sua conta e o seu cabeçalho."""

from dataclasses import dataclass

from sqlalchemy import text

from src.conversation.session import Session, session_store
from src.db.session import session_scope
from src.i18n import Locale
from src.models.domain import Client
from tests.credit_helpers import make_client


@dataclass(frozen=True)
class Visitor:
    client: Client
    session: Session

    @property
    def cpf(self) -> str:
        return self.client.cpf

    @property
    def headers(self) -> dict[str, str]:
        return {"X-Session-Id": self.session.id}

    def speaking(self, language: str) -> dict[str, str]:
        return {**self.headers, "Accept-Language": language}


def sign_in(client: Client, locale: Locale = "pt-BR") -> Visitor:
    session = session_store.create(locale, country=client.country)
    session.identify(client.cpf, client.nome, (client.data_nascimento,))
    session_store.mark_signed_in(session)
    return Visitor(client, session)


async def new_visitor(
    score: int = 720, limit: str = "8000", *, locale: Locale = "pt-BR", **fields: object
) -> Visitor:
    """Por padrão a Fernanda: teto de 15.000, com faixa de análise até 22.500."""
    return sign_in(await make_client(score, limit, **fields), locale)


async def everything_stored() -> dict[str, list]:
    """Todas as linhas com dado de cliente, para provar que nada mudou ou que nada sobrou."""
    async with session_scope() as session:
        return {
            table: [tuple(row) for row in await session.execute(text(f"SELECT * FROM {table}"))]
            for table in ("clients", "score_events", "limit_requests")
        }
