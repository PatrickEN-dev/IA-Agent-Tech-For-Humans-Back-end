"""As frases dos críticos, ditas no chat: nenhuma delas pode mudar o limite, nem abrir proposta.

O classificador já tem a sua tabela. Aqui importa o que o cliente vive, com o motor no meio,
inclusive dentro do fluxo de aumento, em que qualquer número era aceito.
"""

import pytest
from httpx import AsyncClient

from tests.chat_helpers import talk_as
from tests.test_conversation_ux import authenticate, say
from tests.test_nlu_rules import NO_ACTION

ENTRY_POINTS = [None, "meu limite", "quero aumentar meu limite", "raise my limit"]

NOT_REQUESTS = [message for message, _ in NO_ACTION] + [
    "meu ramal é 4321",
    "tô devendo 12 mil no banco",
    "12 mil é muito",
    "ganho 9 mil por mês",
    "gastei 9 mil",
    "minha renda é 9 mil",
    "a parcela é de 1200",
    "tenho 9 mil de dívida",
    "paguei 12 mil de aluguel",
    "meu limite era 12 mil",
    "por que não 12 mil?",
    "quanto fica a parcela de 12 mil?",
    "por que meu limite não é 4 mil?",
    "my extension number is 4321",
    "I owe 12000 to the bank",
    "I earn 9000 a month",
    "I spent 9000 last month",
    "my rent is 1200",
    "12000 is too much",
    "my limit was 900, why did it drop?",
    "do I have a 12000 limit?",
    "do not increase my limit to 9000",
    "I don't want 12000, it's too much",
    "never mind, 12000 is a lot",
    "why is it not 12000?",
    "my wife wants to raise hers to 9000",
]


@pytest.mark.parametrize("entry", ENTRY_POINTS)
async def test_the_limit_stays_where_it_was(client: AsyncClient, entry: str | None) -> None:
    talk = await talk_as(client)
    for message in NOT_REQUESTS:
        if entry:
            await talk.say(entry)
        data = await talk.say(message)
        assert data["proposed_action"] is None, (message, data["message"])
        assert data["decision"] is None, message
        # Mesmo quem responde "sim" em seguida não pode acabar com um limite de 12 mil.
        await talk.say("cancelar")
    assert await talk.limit() == 8000 and await talk.decisions() == []


@pytest.mark.parametrize("message", ["that's wrong", "there's a mistake", "no, that's ok"])
async def test_an_apostrophe_does_not_accept_the_offer(client: AsyncClient, message: str) -> None:
    session_id = await authenticate(client)
    await say(client, session_id, "meu limite")
    data = await say(client, session_id, message)
    assert data["state"] == "authenticated"
