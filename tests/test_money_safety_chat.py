"""As frases dos críticos, ditas no chat: nenhuma delas pode mudar o limite.

O classificador já tem a sua tabela. Aqui importa o que o cliente vive, com o orquestrador
no meio, inclusive dentro do fluxo de aumento, em que qualquer número era aceito.
"""

import pytest
from httpx import AsyncClient

from tests.test_conversation_ux import authenticate, say
from tests.test_nlu_rules import NO_ACTION

ENTRY_POINTS = [None, "meu limite", "quero aumentar meu limite"]


async def _limit(client: AsyncClient, session_id: str) -> str:
    data = await say(client, session_id, "qual meu limite?")
    return data["message"].split("\n")[0]


@pytest.mark.asyncio
@pytest.mark.parametrize("entry", ENTRY_POINTS)
async def test_the_limit_stays_where_it_was(client: AsyncClient, entry: str | None) -> None:
    session_id = await authenticate(client)
    before = await _limit(client, session_id)
    for message, _ in NO_ACTION:
        if entry:
            await say(client, session_id, entry)
        data = await say(client, session_id, message)
        assert "Aprovado" not in data["message"], message
        await say(client, session_id, "cancelar")
        assert await _limit(client, session_id) == before, message


@pytest.mark.asyncio
@pytest.mark.parametrize("message", ["that's wrong", "there's a mistake", "no, that's ok"])
async def test_an_apostrophe_does_not_accept_the_offer(client: AsyncClient, message: str) -> None:
    session_id = await authenticate(client)
    await say(client, session_id, "meu limite")
    data = await say(client, session_id, message)
    assert data["state"] == "authenticated"
