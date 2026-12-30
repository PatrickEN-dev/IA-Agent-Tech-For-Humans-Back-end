"""Uma conversa pelo HTTP com um cliente criado para o teste, e o que ela deixou no banco."""

from decimal import Decimal

from httpx import AsyncClient

from src.models.domain import Client, Decision
from src.services.decision_service import DecisionService
from src.services.support_service import SupportCase, SupportService
from tests.credit_helpers import make_client, reload

BIRTHDATE = "18/04/1988"


class Talk:
    def __init__(self, client: AsyncClient, customer: Client) -> None:
        self._client = client
        self.customer = customer
        self.session_id: str | None = None

    async def say(self, *messages: str) -> dict:
        """Manda as mensagens em ordem e devolve a última resposta."""
        for message in messages:
            payload = {"session_id": self.session_id, "message": message}
            data = await self._post("/unified/chat", payload)
            # O texto do login é de outro fluxo.
            if data["authenticated"]:
                assert "—" not in data["message"] and "{" not in data["message"], data["message"]
        return data

    async def settle(self, action_id: str, decision: str = "confirm") -> dict:
        payload = {"session_id": self.session_id, "decision": decision}
        return await self._post(f"/unified/actions/{action_id}", payload)

    async def _post(self, url: str, payload: dict) -> dict:
        response = await self._client.post(url, json=payload)
        assert response.status_code == 200, response.text
        data = response.json()
        self.session_id = data["session_id"]
        return data

    async def sign_in(self) -> dict:
        data = await self.say(self.customer.cpf, BIRTHDATE)
        assert data["authenticated"] is True
        return data

    async def limit(self) -> Decimal:
        return (await reload(self.customer)).limite_atual

    async def decisions(self) -> list[Decision]:
        """Da mais nova para a mais antiga."""
        return await DecisionService().list_decisions(self.customer.cpf)

    async def cases(self) -> list[SupportCase]:
        return await SupportService().list_cases(self.customer.cpf)


async def talk_as(client: AsyncClient, score: int = 720, limit: str = "8000") -> Talk:
    """Por padrão a Fernanda: score 720, limite 8.000, teto 15.000 e análise até 22.500."""
    talk = Talk(client, await make_client(score=score, limit=limit))
    await talk.sign_in()
    return talk
