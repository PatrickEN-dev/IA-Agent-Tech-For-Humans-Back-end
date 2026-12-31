"""Uma conversa pelo HTTP, como o front a faz: guarda o id de sessão que cada resposta devolve."""

from httpx import AsyncClient
from sqlalchemy import func, select

from src.conversation.session import Session, session_store
from src.db.models import ClientModel
from src.db.session import session_scope


class Chat:
    def __init__(
        self, client: AsyncClient, locale: str = "pt-BR", country: str | None = None
    ) -> None:
        self._client = client
        self.locale = locale
        # Sem ele, como a interface antiga: ela nunca informa o país.
        self.country = country
        self.session_id: str | None = None

    async def say(self, *messages: str) -> dict:
        """Manda as mensagens em ordem e devolve a última resposta."""
        for message in messages:
            payload = {"session_id": self.session_id, "message": message, "locale": self.locale}
            if self.country:
                payload["country"] = self.country
            response = await self._client.post("/unified/chat", json=payload)
            assert response.status_code == 200, response.text
            data = response.json()
            self.session_id = data["session_id"]
        return data

    @property
    def session(self) -> Session:
        session = session_store.get(self.session_id)
        assert session is not None
        return session

    async def snapshot(self) -> str:
        headers = {"X-Session-Id": self.session_id or ""}
        response = await self._client.get("/unified/session", headers=headers)
        assert response.status_code == 200
        return response.text


async def accounts(origin: str) -> list[ClientModel]:
    """Os clientes desta origem que existem no banco agora."""
    async with session_scope() as session:
        stmt = select(ClientModel).where(ClientModel.origem == origin)
        return list((await session.scalars(stmt)).all())


async def rows_of(model: type, cpf: str) -> int:
    async with session_scope() as session:
        stmt = select(func.count()).select_from(model).where(model.cpf_cliente == cpf)
        return int(await session.scalar(stmt) or 0)
