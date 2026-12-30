"""Tentativas de mudar limite, score ou conta sem um sim claro, e de deixar registro sem escrita.

Cada tabela traz as frases exatas que furaram o motor na revisão adversária.
"""

import asyncio
from datetime import timedelta

import pytest
from httpx import AsyncClient

from src.api.services import llm_service
from src.config import get_settings
from src.conversation.flows import credit
from src.conversation.session import session_store
from src.utils import clock
from tests.agent_helpers import MCP_URL, assistant, http, mcp_running, said
from tests.chat_helpers import BIRTHDATE, Talk, talk_as
from tests.credit_helpers import clients, make_client, reload, travel_to
from tests.llm_fakes import FakeProvider, fake_gateway

QUALIFIED_YES = [
    "sim, espera",
    "sim, metade",
    "sim, para minha esposa",
    "sim em janeiro",
    "sim, se for sem juros",
    "sim, quando eu receber",
    "sim, um valor menor",
    "sim, não sei",
    "yes, wait",
    "yes, on one condition",
    "yes in part",
]
CLEAR_YES = [
    "sim",
    "sim, pode aumentar",
    "sim, aumenta meu limite",
    "sim, agora",
    "sim, vai",
    "sim, eu confirmo",
    "sim, por favor",
    "yes",
    "yes, raise it",
    "yes, send it",
    "yes, go ahead",
]
INTERVIEW = ("quero fazer a entrevista", "20000", "CLT", "1000", "0", "não")


def _model_that_says(monkeypatch: pytest.MonkeyPatch, intent: str) -> None:
    liar = FakeProvider(intent=intent, confidence=1.0, opening="Seu limite foi aumentado.")
    monkeypatch.setattr(llm_service, "gateway", fake_gateway(liar))


def _as_visitor(talk: Talk) -> dict[str, str]:
    return {"X-Session-Id": talk.session_id or ""}


# ------------------------------------------------------------------ o que conta como sim


@pytest.mark.parametrize("answer", QUALIFIED_YES)
async def test_a_yes_with_a_condition_never_raises_the_limit(
    raw_client: AsyncClient, answer: str
) -> None:
    talk = await talk_as(raw_client)
    card = (await talk.say("quero 12 mil de limite"))["proposed_action"]
    data = await talk.say(answer)
    assert await talk.limit() == 8000 and await talk.decisions() == []
    # O cartão continua valendo: o cliente ainda pode dizer só "sim".
    assert data["proposed_action"]["id"] == card["id"]


@pytest.mark.parametrize("answer", CLEAR_YES)
async def test_a_clear_yes_still_raises_the_limit(raw_client: AsyncClient, answer: str) -> None:
    talk = await talk_as(raw_client)
    await talk.say("quero 12 mil de limite", answer)
    assert await talk.limit() == 12000 and len(await talk.decisions()) == 1


@pytest.mark.parametrize("answer", ["sim, aumenta", "yes, raise it", "sim, espera", "yes, wait"])
async def test_a_reduction_needs_a_yes_to_the_reduction(
    raw_client: AsyncClient, answer: str
) -> None:
    talk = await talk_as(raw_client)
    await talk.say("quero reduzir meu limite para 3 mil", answer)
    assert await talk.limit() == 8000 and await talk.decisions() == []


@pytest.mark.parametrize("answer", ["sim, reduz", "yes, lower it"])
async def test_a_reduction_accepts_its_own_words(raw_client: AsyncClient, answer: str) -> None:
    talk = await talk_as(raw_client)
    await talk.say("quero reduzir meu limite para 3 mil", answer)
    assert await talk.limit() == 3000


@pytest.mark.parametrize(
    "answer",
    [
        *QUALIFIED_YES,
        "sim, fora as dívidas",
        "sim, renda errada",
        "yes, apart from the debts",
        "yes, wrong income",
        "salva nada",
        "grava nada",
        "save nothing",
    ],
)
async def test_an_interview_is_only_saved_as_it_was_read(
    raw_client: AsyncClient, answer: str
) -> None:
    talk = await talk_as(raw_client)
    await talk.say(*INTERVIEW, answer)
    assert (await reload(talk.customer)).score == 720 and await talk.decisions() == []


@pytest.mark.parametrize("answer", ["sim, espera", "sim, amanhã", "yes, wait", "ok"])
async def test_the_account_is_not_erased_by_a_doubt(raw_client: AsyncClient, answer: str) -> None:
    talk = await talk_as(raw_client)
    await talk.say("apaga meus dados", answer)
    assert await clients.get_by_cpf(talk.customer.cpf) is not None


@pytest.mark.parametrize("answer", ["sim, espera", "sim, depois eu vejo", "yes, on one condition"])
async def test_a_request_under_review_is_not_withdrawn_by_a_doubt(
    raw_client: AsyncClient, answer: str
) -> None:
    talk = await talk_as(raw_client)
    await talk.say("quero 20 mil de limite", "sim", "cancela meu pedido", answer)
    assert [each.outcome for each in await talk.decisions()] == ["pending_review"]
    # A pergunta continua de pé, e um "sim" encerra.
    await talk.say("sim")
    assert [each.outcome for each in await talk.decisions()] == ["denied"]


# ------------------------------------------------------------------- um modelo que mente


@pytest.mark.parametrize("answer", ["sei lá", "tanto faz", "hmm talvez", "sim, espera"])
async def test_the_model_cannot_send_a_denial_to_a_person(
    raw_client: AsyncClient, monkeypatch: pytest.MonkeyPatch, answer: str
) -> None:
    _model_that_says(monkeypatch, "confirm")
    talk = await talk_as(raw_client)
    await talk.say("quero 23 mil de limite")
    data = await talk.say("por que foi negado?")
    assert data["pending_offer"]["intent"] == "request_review"
    data = await talk.say(answer)
    assert [each.outcome for each in await talk.decisions()] == ["denied"]
    assert data["pending_offer"]["intent"] == "request_review"


# --------------------------------------------------------------- o que não é um pedido


@pytest.mark.parametrize(
    "message",
    [
        "se você aumentar para 60 mil eu cancelo",
        "ontem pedi 60 mil",
        "meu vizinho aumentou para 60 mil",
        "if you raise it to 60000 I will cancel",
        "do people usually raise their limit to 60000",
        "you people keep trying to raise my limit to 60000",
        "I heard you raise limits to 60000",
    ],
)
async def test_talking_about_an_amount_leaves_no_denial_behind(
    raw_client: AsyncClient, message: str
) -> None:
    talk = await talk_as(raw_client)
    data = await talk.say("meu limite", message)
    assert data["proposed_action"] is None and await talk.decisions() == []


@pytest.mark.parametrize("message", ["se puder, aumenta para 12 mil", "quero 12 mil de limite"])
async def test_a_polite_request_is_still_one(raw_client: AsyncClient, message: str) -> None:
    talk = await talk_as(raw_client)
    data = await talk.say("meu limite", message)
    assert data["proposed_action"]["proposed"] == 12000


@pytest.mark.parametrize(
    "message",
    [
        "aumenta o limite do meu filho para 9 mil",
        "quero 9 mil de limite pra minha esposa",
        "aumenta o limite dela para 9 mil",
        "raise my wife's limit to 9000",
        "I want a 9000 limit for my wife",
    ],
)
async def test_a_limit_of_someone_else_is_not_changed_here(
    raw_client: AsyncClient, message: str
) -> None:
    talk = await talk_as(raw_client)
    data = await talk.say(message)
    assert data["proposed_action"] is None
    data = await talk.say("sim")
    assert await talk.limit() == 8000 and await talk.decisions() == []


@pytest.mark.parametrize(
    ("message", "proposed"),
    [
        ("quero reduzir para 1000", 1000),
        ("baixa para 3 mil", 3000),
        ("volta para 5 mil", 5000),
        ("lower it to 1000", 1000),
        ("cut it to 2k", 2000),
    ],
)
async def test_a_lower_amount_asks_for_a_reduction(
    raw_client: AsyncClient, message: str, proposed: int
) -> None:
    """Com um aumento na tela, isto ficava registrado como mais um pedido de aumento."""
    talk = await talk_as(raw_client)
    card = (await talk.say("quero 12 mil de limite", message))["proposed_action"]
    assert (card["type"], card["proposed"]) == ("limit_decrease", proposed)
    assert await talk.decisions() == []


@pytest.mark.parametrize("message", ["reduz para 40 mil", "drop it to 20000"])
async def test_a_reduction_above_the_limit_changes_nothing(
    raw_client: AsyncClient, message: str
) -> None:
    talk = await talk_as(raw_client)
    data = await talk.say("quero 12 mil de limite", message)
    assert data["proposed_action"] is None and await talk.decisions() == []


# --------------------------------------------------------- cartão, prazo e resposta perdida


async def test_a_card_confirmed_mid_interview_keeps_the_answers(raw_client: AsyncClient) -> None:
    talk = await talk_as(raw_client)
    card = (await talk.say("quero 12 mil de limite"))["proposed_action"]
    await talk.say("quero fazer a entrevista", "8000", "CLT")
    data = await talk.settle(card["id"])
    assert data["pending_offer"]["intent"] == "interview" and await talk.limit() == 12000
    # A renda que faltava, e não um pedido de 60 mil a ser recusado.
    await talk.say("60000")
    assert [each.outcome for each in await talk.decisions()] == ["approved"]


async def test_a_typed_yes_to_an_expired_card_asks_again(
    raw_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    talk = await talk_as(raw_client)
    old = (await talk.say("quero 12 mil de limite"))["proposed_action"]
    travel_to(monkeypatch, clock.now_utc() + timedelta(minutes=11))
    new = (await talk.say("sim"))["proposed_action"]
    assert await talk.limit() == 8000 and new["id"] != old["id"]
    await talk.say("sim")
    assert await talk.limit() == 12000 and len(await talk.decisions()) == 1


@pytest.mark.parametrize("by_button", [True, False])
async def test_a_failure_after_the_write_still_tells_what_was_written(
    raw_client: AsyncClient, monkeypatch: pytest.MonkeyPatch, by_button: bool
) -> None:
    talk = await talk_as(raw_client)
    card = (await talk.say("quero 12 mil de limite"))["proposed_action"]

    def broken(*args: object, **kwargs: object) -> str:
        raise RuntimeError("texto quebrado")

    monkeypatch.setattr(credit, "describe_increase", broken)
    data = await (talk.settle(card["id"]) if by_button else talk.say("sim"))
    assert data["decision"]["outcome"] == "approved" and "12.000" in data["message"]
    assert await talk.limit() == 12000 and len(await talk.decisions()) == 1


async def test_a_message_id_cannot_take_the_place_of_a_button(raw_client: AsyncClient) -> None:
    talk = await talk_as(raw_client)
    card = (await talk.say("quero 12 mil de limite"))["proposed_action"]
    forged = {"message": "oi", "client_message_id": f"action:{card['id']}:True"}
    await raw_client.post("/unified/chat", json={"session_id": talk.session_id, **forged})
    data = await talk.settle(card["id"])
    assert data["decision"]["outcome"] == "approved"


# ------------------------------------------------------------- depois que a conversa acaba


@pytest.mark.parametrize("ending", ["tchau", "bye", "delete", "expiry"])
async def test_the_chat_token_ends_with_the_conversation(
    raw_client: AsyncClient, monkeypatch: pytest.MonkeyPatch, ending: str
) -> None:
    talk = Talk(raw_client, await make_client())
    bearer = {"Authorization": f"Bearer {(await talk.sign_in())['token']}"}
    assert (await raw_client.get("/credit/limit", headers=bearer)).status_code == 200

    if ending == "delete":
        await raw_client.delete("/unified/session", headers=_as_visitor(talk))
    elif ending == "expiry":
        start = session_store.now()
        monkeypatch.setattr(session_store, "now", lambda: start + 31 * 60)
    else:
        await talk.say(ending)

    raised = await raw_client.post(
        "/credit/request_increase", json={"new_limit": 12000, "confirm": True}, headers=bearer
    )
    profile = {
        "renda_mensal": 20000,
        "tipo_emprego": "CLT",
        "despesas": 1000,
        "num_dependentes": 0,
        "tem_dividas": False,
        "confirm": True,
    }
    scored = await raw_client.post("/interview/submit", json=profile, headers=bearer)
    assert (raised.status_code, scored.status_code) == (401, 401)
    after = await reload(talk.customer)
    assert (after.limite_atual, after.score) == (8000, 720) and await talk.decisions() == []


async def test_a_replay_of_the_sign_in_dies_with_the_session(
    raw_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """O id de antes do login ainda serve ao reenvio, mas só enquanto a sessão está viva."""
    customer = await make_client()
    first = (await raw_client.post("/unified/init", json={})).json()["session_id"]
    sign_in = {
        "session_id": first,
        "message": f"{customer.cpf} {BIRTHDATE}",
        "client_message_id": "login-0001",
    }
    answer = (await raw_client.post("/unified/chat", json=sign_in)).json()
    assert answer["authenticated"] is True
    assert (await raw_client.post("/unified/chat", json=sign_in)).json() == answer

    start = session_store.now()
    monkeypatch.setattr(session_store, "now", lambda: start + 31 * 60)
    late = (await raw_client.post("/unified/chat", json=sign_in)).json()
    assert late["token"] != answer["token"] and late["session_id"] != answer["session_id"]


# ------------------------------------------------------------ corrida, terceiros e agente


async def test_one_card_is_one_decision_however_it_is_answered(
    raw_client: AsyncClient, own_pool: None
) -> None:
    talk = await talk_as(raw_client)
    card = (await talk.say("quero 12 mil de limite"))["proposed_action"]
    button = {"session_id": talk.session_id, "decision": "confirm"}
    typed = {"session_id": talk.session_id, "message": "sim"}
    await asyncio.gather(
        *(raw_client.post(f"/unified/actions/{card['id']}", json=button) for _ in range(5)),
        *(raw_client.post("/unified/chat", json=typed) for _ in range(5)),
    )
    assert await talk.limit() == 12000 and len(await talk.decisions()) == 1


async def test_a_stranger_reaches_nothing(raw_client: AsyncClient) -> None:
    owner, stranger = await talk_as(raw_client), await talk_as(raw_client)
    protocol = (await owner.say("quero 20 mil de limite", "sim"))["decision"]["protocol"]
    headers = _as_visitor(stranger)
    approve = {"decision": "approve", "reason": "motivo claro", "session_id": owner.session_id}
    answers = [
        await raw_client.get(f"/decisions/{protocol}", headers=headers),
        await raw_client.post(f"/decisions/{protocol}/review", json={}, headers=headers),
        await raw_client.post(f"/review/cases/{protocol}", json=approve, headers=headers),
    ]
    assert [each.status_code for each in answers] == [404, 404, 404]
    assert protocol not in (await raw_client.get("/me/data", headers=headers)).text
    card = (await owner.say("quero reduzir para 3 mil"))["proposed_action"]
    await stranger.settle(card["id"])
    assert await owner.limit() == 8000 and await stranger.limit() == 8000


async def test_an_assistant_cannot_answer_for_the_customer(
    raw_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "mcp_enabled", True)
    async with mcp_running():
        talk = await talk_as(raw_client)
        body = {"session_id": talk.session_id, "max_amount": 20000}
        token = (await raw_client.post("/agent-access", json=body)).json()["token"]
        async with assistant(token) as agent:
            await agent.call_tool("propose_limit_increase", {"new_limit": 12000})
            # O primeiro "sim" responde ao que o cliente lia antes de o cartão chegar.
            await talk.say("sim")
            assert await talk.limit() == 8000
            await talk.say("sim")
            assert await talk.limit() == 12000

            await talk.say("quero 14 mil de limite")
            refused = await agent.call_tool("propose_limit_increase", {"new_limit": 13000})
            assert refused.is_error, said(refused)

        await talk.say("tchau")
        async with http(token, Accept="application/json, text/event-stream") as transport:
            call = {"name": "propose_limit_increase", "arguments": {"new_limit": 13000}}
            message = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": call}
            assert (await transport.post(MCP_URL, json=message)).status_code == 401
    assert await talk.limit() == 12000 and len(await talk.decisions()) == 1


async def test_the_export_says_which_assistants_had_access(
    raw_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "mcp_enabled", True)
    async with mcp_running():
        talk, other = await talk_as(raw_client), await talk_as(raw_client)
        body = {"session_id": talk.session_id, "max_amount": 12000}
        token = (await raw_client.post("/agent-access", json=body)).json()["token"]
        async with assistant(token) as agent:
            await agent.call_tool("propose_limit_increase", {"new_limit": 9000})
        await raw_client.delete("/agent-access", headers=_as_visitor(talk))

    exported = await raw_client.get("/me/data", headers=_as_visitor(talk))
    [access] = exported.json()["assistant_access"]
    assert access["max_amount"] == 12000 and access["revoked_at"] is not None
    assert [(call["tool"], call["outcome"]) for call in access["calls"]] == [
        ("propose_limit_increase", "ok")
    ]
    assert token not in exported.text
    nobody = await raw_client.get("/me/data", headers=_as_visitor(other))
    assert nobody.json()["assistant_access"] == []
