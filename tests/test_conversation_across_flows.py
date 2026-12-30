"""A conversa inteira, de um assunto para o outro: trocar no meio, voltar, recarregar, sair, disputar.

Cada fluxo tem os testes dele. Aqui ficam as costuras, que é onde uma resposta certa vai parar na
pergunta errada.
"""

import asyncio

import pytest

from src.conversation.session import session_store
from tests.chat_helpers import BIRTHDATE, Talk, talk_as
from tests.conftest import ChatClient

LOCALES = ["pt-BR", "en"]
SAY = {
    "pt-BR": {
        "interview": "quero fazer a entrevista", "income": "8 mil", "job": "CLT", "spend": "3 mil",
        "none": "nenhum", "no": "não", "yes": "sim", "limit": "qual é o meu limite?",
        "dollar": "cotação do dólar", "raise": "quero 12 mil de limite", "person": "quero falar com um atendente",
        "stolen": "roubaram meu cartão", "bye": "tchau", "back": "voltar", "switch": "speak English please",
        "resume": "Quer continuar a entrevista", "more": "Posso ajudar com mais alguma coisa?",
    },
    "en": {
        "interview": "I want to do the interview", "income": "8000", "job": "full-time employee", "spend": "3000",
        "none": "none", "no": "no", "yes": "yes", "limit": "what is my limit?",
        "dollar": "dollar rate", "raise": "I want a 12000 limit", "person": "I want to talk to a person",
        "stolen": "my card was stolen", "bye": "goodbye", "back": "go back", "switch": "fala português",
        "resume": "where we left off", "more": "Can I help with anything else?",
    },
}  # fmt: skip


@pytest.fixture(params=LOCALES)
def words(request: pytest.FixtureRequest) -> dict[str, str]:
    return SAY[request.param]


async def reload_page(client: ChatClient, talk: Talk) -> dict:
    """O F5: a tela só tem o id e se redesenha com o que o servidor conta."""
    response = await client.get("/unified/session", headers={"X-Session-Id": talk.session_id})
    assert response.status_code == 200
    return response.json()


# ------------------------------------------------------------------ um assunto dentro do outro


@pytest.mark.parametrize("aside", ["limit", "dollar", "person"])
async def test_the_interview_waits_for_another_subject(client: ChatClient, words, aside: str) -> None:
    """Uma pergunta só no fim da resposta, e o "sim" responde a ela."""
    talk = await talk_as(client)
    data = await talk.say(words["interview"], words["income"], words["job"], words[aside])
    assert data["pending_offer"] == {"intent": "interview"} and words["resume"] in data["message"]
    assert data["message"].count("?") == 1 and words["more"] not in data["message"]
    data = await talk.say(words["yes"])
    assert data["state"] == "interview_expenses"
    data = await talk.say(words["spend"], words["none"], words["no"], words["yes"])
    assert data["decision"]["kind"] == "interview"


async def test_an_increase_in_the_middle_of_the_interview(client: ChatClient, words) -> None:
    """O cartão vem na frente. A volta à entrevista só é oferecida depois dele resolvido."""
    talk = await talk_as(client)
    data = await talk.say(words["interview"], words["income"], words["raise"])
    assert data["proposed_action"]["proposed"] == 12000 and data["pending_offer"] is None
    data = await talk.say(words["yes"])
    assert data["decision"]["outcome"] == "approved" and await talk.limit() == 12000
    assert data["pending_offer"] == {"intent": "interview"}
    assert (await talk.say(words["yes"]))["state"] == "interview_employment"


async def test_theft_in_the_middle_does_not_sell_anything(client: ChatClient, words) -> None:
    talk = await talk_as(client)
    data = await talk.say(words["raise"], words["stolen"])
    assert data["proposed_action"] is None and data["insight"]["code"] == "urgent_security"
    await talk.say(words["yes"])
    assert await talk.limit() == 8000 and await talk.decisions() == []


async def test_going_back_one_question(client: ChatClient, words) -> None:
    talk = await talk_as(client)
    data = await talk.say(words["interview"], words["income"], words["job"], words["back"])
    assert data["state"] == "interview_employment"
    assert (await talk.say(words["back"]))["state"] == "interview_income"
    # A resposta nova vale no lugar da antiga.
    data = await talk.say("9000", words["job"], words["spend"], words["none"], words["no"])
    assert "9.000,00" in data["message"] or "9,000.00" in data["message"]
    assert (await talk.say(words["back"]))["state"] == "interview_debts"


# ------------------------------------------------------------------ idioma no meio do caminho


async def test_switching_language_keeps_the_card(client: ChatClient, words) -> None:
    talk = await talk_as(client)
    before = await talk.say(words["raise"])
    after = await talk.say(words["switch"])
    assert after["locale"] != before["locale"]
    assert after["proposed_action"] == before["proposed_action"]
    other = SAY[after["locale"]]
    assert (await talk.say(other["yes"]))["decision"]["outcome"] == "approved"


async def test_switching_language_keeps_the_offer(client: ChatClient, words) -> None:
    talk = await talk_as(client)
    offered = await talk.say(words["limit"])
    data = await talk.say(words["switch"])
    assert data["pending_offer"] == offered["pending_offer"]
    # Quem trocou o idioma não errou a resposta.
    assert "Não entendi" not in data["message"] and "didn't" not in data["message"]
    assert (await talk.say(SAY[data["locale"]]["yes"]))["state"] == "credit_increase_flow"


# ------------------------------------------------------------------ recarregar a página


@pytest.mark.parametrize("path", [("limit",), ("raise",), ("interview", "income"), ("raise", "yes")])
async def test_reloading_shows_the_same_conversation(client: ChatClient, words, path) -> None:
    talk = await talk_as(client)
    data = await talk.say(*(words[step] for step in path))
    page = await reload_page(client, talk)
    for signal in page.keys() & data.keys():
        assert page[signal] == data[signal], signal
    last = page["messages"][-1]
    assert (last["id"], last["content"]) == (data["message_id"], data["message"])
    assert (last["decision"], last["trace"]) == (data["decision"], data["trace"])
    # Recarregar não é uma mensagem: nada muda para quem recarrega de novo.
    assert await reload_page(client, talk) == page


# ------------------------------------------------------------------ duas mensagens ao mesmo tempo


async def test_button_and_typed_yes_at_once(client: ChatClient, words) -> None:
    talk = await talk_as(client)
    card = (await talk.say(words["raise"]))["proposed_action"]
    answers = await asyncio.gather(
        talk.settle(card["id"]), talk.say(words["yes"]), talk.settle(card["id"])
    )
    assert len(await talk.decisions()) == 1 and await talk.limit() == 12000
    assert {each["decision"]["protocol"] for each in answers if each["decision"]} == {
        (await talk.decisions())[0].protocol
    }


async def test_two_subjects_at_once_do_not_mix(client: ChatClient, words) -> None:
    """Uma espera a outra: a segunda encontra a entrevista aberta e a deixa guardada."""
    talk = await talk_as(client)
    await talk.say(words["interview"], words["income"])
    await asyncio.gather(talk.say(words["job"]), talk.say(words["dollar"]))
    page = await reload_page(client, talk)
    assert [message["role"] for message in page["messages"][-4:]] == ["user", "assistant"] * 2
    data = await talk.say(words["yes"] if page["pending_offer"] else words["limit"])
    assert data["authenticated"] is True and await talk.decisions() == []


# ------------------------------------------------------------------ acabar e voltar


async def test_expiry_in_the_middle_starts_clean(client: ChatClient, words) -> None:
    talk = await talk_as(client)
    data = await talk.say(words["raise"])
    session_store.get(talk.session_id).last_activity -= 10_000
    old, card = talk.session_id, data["proposed_action"]
    data = await talk.settle(card["id"])
    assert data["authenticated"] is False and data["decision"] is None
    assert data["session_id"] != old and data["locale"] in LOCALES
    assert ("expirou" if data["locale"] == "pt-BR" else "expired") in data["message"]
    assert await talk.limit() == 8000


async def test_goodbye_and_return(client: ChatClient, words) -> None:
    talk = await talk_as(client)
    data = await talk.say(words["raise"], words["bye"])
    assert data["state"] == "goodbye" and data["proposed_action"] is None and data["token"] is None
    data = await talk.say(words["yes"])
    assert data["authenticated"] is False and await talk.limit() == 8000
    data = await talk.say(talk.customer.cpf, BIRTHDATE, words["limit"])
    assert data["authenticated"] is True and "8" in data["message"]
    page = await reload_page(client, talk)
    assert talk.customer.cpf not in str(page["messages"])


async def test_the_old_id_brings_nothing_back_after_goodbye(raw_client, words) -> None:
    """O reenvio da data de nascimento recebe a resposta do login, com nome e token. Só até sair."""
    customer = (await talk_as(raw_client)).customer
    before = (await raw_client.post("/unified/init")).json()["session_id"]

    async def send(session_id: str, message: str, key: str) -> dict:
        body = {"session_id": session_id, "message": message, "client_message_id": key}
        return (await raw_client.post("/unified/chat", json=body)).json()

    await send(before, customer.cpf, "envio-0001")
    login = await send(before, BIRTHDATE, "envio-0002")
    assert login["token"] and (await send(before, BIRTHDATE, "envio-0002")) == login
    await send(login["session_id"], words["bye"], "envio-0003")
    again = await send(before, BIRTHDATE, "envio-0002")
    assert again["token"] is None and again["authenticated"] is False


async def test_erasing_the_account_ends_the_other_tab(client: ChatClient) -> None:
    here = await talk_as(client)
    there = Talk(client, here.customer)
    await there.sign_in()
    await here.say("quero apagar meus dados")
    assert (await here.say("sim"))["state"] == "goodbye"
    response = await client.get("/unified/session", headers={"X-Session-Id": there.session_id})
    assert response.status_code == 404
    assert (await there.say("meu limite"))["authenticated"] is False
