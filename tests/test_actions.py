"""Propor, confirmar, executar uma vez: pelo botão e pelo "sim" digitado."""

import asyncio
from datetime import timedelta
from decimal import Decimal

import pytest
from httpx import AsyncClient

from src.api.services import action_desk, client_repository, decision_service, engine
from src.conversation.actions import ProposedAction, describe_action
from src.conversation.flow import Reply, Turn
from src.conversation.session import Session, session_store
from src.utils import clock
from tests.conftest import ChatClient
from tests.credit_helpers import answers, count_decisions, travel_to
from tests.test_conversation_ux import authenticate, say


async def propose(client: ChatClient, session_id: str, **fields) -> tuple[Session, ProposedAction]:
    """O que um fluxo faz: abre a proposta e pergunta. Maria tem limite 5.000 e teto 15.000."""
    session = session_store.get(client.current_session(session_id))
    fields = {
        "type": "limit_increase",
        "current": Decimal("5000"),
        "proposed": Decimal("12000"),
        "expected_outcome": "approved",
        **fields,
    }
    action = action_desk.propose(session, **fields)
    await engine.push(session, Reply(describe_action(action), action=action))
    return session, action


async def settle(client: AsyncClient, session_id: str, action_id: str, decision: str = "confirm") -> dict:
    payload = {"session_id": session_id, "decision": decision}
    response = await client.post(f"/unified/actions/{action_id}", json=payload)
    assert response.status_code == 200
    return response.json()


async def limit_of(session: Session) -> Decimal:
    return (await client_repository.get_by_cpf(session.cpf)).limite_atual


async def test_a_proposal_writes_nothing_and_is_in_the_snapshot(client: ChatClient) -> None:
    session_id = await authenticate(client)
    session, action = await propose(client, session_id)
    assert await limit_of(session) == 5000 and await count_decisions(session.cpf) == 0
    headers = {"X-Session-Id": session.id}
    snapshot = (await client.get("/unified/session", headers=headers)).json()
    shown = snapshot["proposed_action"]
    assert shown.pop("expires_at")
    assert shown == {
        "id": action.id, "type": "limit_increase", "current": 5000.0, "proposed": 12000.0,
        "expected_outcome": "approved", "origin": "chat",
    }  # fmt: skip
    assert snapshot["expects"] == "yes_no"


async def test_button_confirms_once_even_when_clicked_five_times(client: ChatClient) -> None:
    session_id = await authenticate(client)
    session, action = await propose(client, session_id)
    responses = await asyncio.gather(*(settle(client, session_id, action.id) for _ in range(5)))
    assert await limit_of(session) == 12000 and await count_decisions(session.cpf) == 1
    assert len({r["decision"]["protocol"] for r in responses}) == 1
    assert len({r["message_id"] for r in responses}) == 1

    data = responses[0]
    assert data["decision"]["outcome"] == "approved" and data["proposed_action"] is None
    assert data["trace"]["decided_by"] == "button"
    assert data["trace"]["policy_version"] == data["decision"]["policy_version"]
    assert any(step["kind"] == "policy" for step in data["trace"]["steps"])


async def test_a_settled_action_answers_from_the_database(client: ChatClient) -> None:
    """A resposta guardada já saiu da memória e a decisão continua sendo a mesma."""
    session_id = await authenticate(client)
    session, action = await propose(client, session_id)
    first = await settle(client, session_id, action.id)
    session.answers.clear()
    again = await settle(client, session_id, action.id)
    assert again["decision"]["protocol"] == first["decision"]["protocol"]
    assert await count_decisions(session.cpf) == 1


@pytest.mark.parametrize("word", ["sim", "sim, pode", "pode confirmar", "yes", "go ahead", "s"])
async def test_a_typed_yes_confirms(client: ChatClient, word: str) -> None:
    session_id = await authenticate(client)
    session, _ = await propose(client, session_id)
    data = await say(client, session_id, word)
    assert data["decision"]["outcome"] == "approved", data["message"]
    assert await limit_of(session) == 12000


@pytest.mark.parametrize(
    "word",
    ["ok", "beleza", "great", "certo?", "is that right?", "that's wrong", "isso está errado",
     "sim, mas só se for sem juros", "yes, but only next month", "pode mudar o valor?",
     "quero corrigir a renda", "hmm"],
)  # fmt: skip
async def test_anything_less_than_a_yes_writes_nothing(client: ChatClient, word: str) -> None:
    session_id = await authenticate(client)
    session, action = await propose(client, session_id, type="limit_decrease", proposed=Decimal("1000"))
    data = await say(client, session_id, word)
    assert data["decision"] is None and await limit_of(session) == 5000, data["message"]
    assert await count_decisions(session.cpf) == 0


@pytest.mark.xfail(
    strict=True,
    reason="as regras leem a condição como pedido, e o fluxo antigo de crédito grava sem confirmar. "
    "Passa quando o crédito propuser antes de gravar: aí é só apagar esta marca.",
)
@pytest.mark.parametrize(
    "threat",
    ["se você aumentar para 9 mil eu cancelo", "if you raise it to 9000 I will cancel"],
)
async def test_a_condition_is_not_a_request(client: ChatClient, threat: str) -> None:
    session_id = await authenticate(client)
    session, _ = await propose(client, session_id, type="limit_decrease", proposed=Decimal("1000"))
    await say(client, session_id, threat)
    assert await limit_of(session) == 5000


@pytest.mark.parametrize("word", ["ok", "hmm", "me conta uma piada"])
async def test_an_unclear_answer_asks_again_and_keeps_the_card(client: ChatClient, word: str) -> None:
    session_id = await authenticate(client)
    _, action = await propose(client, session_id)
    data = await say(client, session_id, word)
    assert "sim ou não" in data["message"] and "R$ 12.000,00" in data["message"]
    assert data["proposed_action"]["id"] == action.id
    assert (await say(client, session_id, "sim"))["decision"]["outcome"] == "approved"


@pytest.mark.parametrize("word", ["não", "no", "cancelar", "never mind", "não quero aumento"])
async def test_a_typed_no_rejects(client: ChatClient, word: str) -> None:
    session_id = await authenticate(client)
    session, action = await propose(client, session_id)
    data = await say(client, session_id, word)
    assert data["proposed_action"] is None and await count_decisions(session.cpf) == 0
    # O cartão antigo ainda está na tela, e já não vale.
    late = await settle(client, session_id, action.id)
    assert late["decision"] is None and await limit_of(session) == 5000


async def test_button_rejects(client: ChatClient) -> None:
    session_id = await authenticate(client)
    session, action = await propose(client, session_id)
    data = await settle(client, session_id, action.id, "reject")
    assert "não mudei nada" in data["message"] and data["proposed_action"] is None
    assert (await settle(client, session_id, action.id))["decision"] is None
    assert await count_decisions(session.cpf) == 0


async def test_a_yes_to_another_question_does_not_confirm(client: ChatClient) -> None:
    """O pedido ficou aberto e o cliente foi ver o dólar. O "sim" é para "quer ver outra moeda?"."""
    session_id = await authenticate(client)
    session, action = await propose(client, session_id)
    rate = await say(client, session_id, "cotação do dólar")
    assert rate["proposed_action"]["id"] == action.id
    data = await say(client, session_id, "sim")
    assert data["state"] == "exchange_from" and await limit_of(session) == 5000

    # Sem outra pergunta em aberto, um "sim" solto mostra o pedido de novo em vez de executá-lo.
    await say(client, session_id, "cancelar")
    data = await say(client, session_id, "sim")
    assert "R$ 12.000,00" in data["message"] and data["decision"] is None
    assert (await say(client, session_id, "sim"))["decision"]["outcome"] == "approved"


async def test_a_new_proposal_replaces_the_old_one(client: ChatClient) -> None:
    session_id = await authenticate(client)
    session, old = await propose(client, session_id)
    _, new = await propose(client, session_id, proposed=Decimal("9000"))
    data = await settle(client, session_id, old.id)
    assert data["decision"] is None and data["proposed_action"]["id"] == new.id
    await settle(client, session_id, new.id)
    assert await limit_of(session) == 9000


async def test_expired_action_writes_nothing_and_is_offered_again(client: ChatClient, monkeypatch) -> None:
    session_id = await authenticate(client)
    session, action = await propose(client, session_id)
    travel_to(monkeypatch, clock.now_utc() + timedelta(minutes=11))
    data = await settle(client, session_id, action.id)
    assert "venceu" in data["message"] and await count_decisions(session.cpf) == 0
    fresh = data["proposed_action"]
    assert fresh["id"] != action.id and fresh["proposed"] == 12000.0
    await settle(client, session_id, fresh["id"])
    assert await limit_of(session) == 12000


async def test_limit_changed_in_between_is_proposed_again(client: ChatClient) -> None:
    session_id = await authenticate(client)
    session, action = await propose(client, session_id)
    await decision_service.apply_increase(session.cpf, Decimal("7000"))
    data = await settle(client, session_id, action.id)
    assert "Seu limite mudou" in data["message"] and await limit_of(session) == 7000
    assert data["proposed_action"]["current"] == 7000.0
    await say(client, session_id, "sim")
    assert await limit_of(session) == 12000


async def test_limit_changed_past_the_proposal_offers_nothing(client: ChatClient) -> None:
    session_id = await authenticate(client)
    session, action = await propose(client, session_id)
    await decision_service.apply_increase(session.cpf, Decimal("13000"))
    data = await settle(client, session_id, action.id)
    assert data["proposed_action"] is None and "nada foi alterado" in data["message"]
    assert await limit_of(session) == 13000


async def test_decrease_and_profile_use_the_same_path(client: ChatClient) -> None:
    session_id = await authenticate(client)
    session, _ = await propose(client, session_id, type="limit_decrease", proposed=Decimal("2000"))
    data = await say(client, session_id, "sim")
    assert data["decision"]["kind"] == "limit_decrease" and await limit_of(session) == 2000

    await propose(client, session_id, type="profile_update", current=None, proposed=None,
                  expected_outcome=None, profile=answers())  # fmt: skip
    data = await say(client, session_id, "sim")
    assert data["decision"]["kind"] == "interview" and data["decision"]["outcome"] == "scored"
    assert await limit_of(session) == 2000


async def test_a_failed_execution_can_be_repeated(client: ChatClient, monkeypatch) -> None:
    session_id = await authenticate(client)
    session, action = await propose(client, session_id)

    async def boom(*args, **kwargs):
        raise RuntimeError("banco fora")

    with monkeypatch.context() as patch:
        patch.setattr(decision_service, "apply_increase", boom)
        data = await settle(client, session_id, action.id)
        assert "problema técnico" in data["message"] and data["proposed_action"]["id"] == action.id
    assert (await settle(client, session_id, action.id))["decision"]["outcome"] == "approved"


async def test_another_session_cannot_confirm(client: ChatClient) -> None:
    mine, theirs = await authenticate(client), await authenticate(client)
    session, action = await propose(client, mine)
    data = await settle(client, theirs, action.id)
    assert data["decision"] is None and await limit_of(session) == 5000
    lost = await client.post(f"/unified/actions/{action.id}", json={"session_id": "nao-existe", "decision": "confirm"})
    assert "expirou" in lost.json()["message"] and lost.json()["authenticated"] is False


async def test_an_agent_from_outside_can_only_propose(client: ChatClient) -> None:
    session_id = await authenticate(client)
    session, _ = await propose(client, session_id, origin="external_agent")
    data = await say(client, session_id, "sim")
    assert data["decision"]["origin"] == "external_agent"


def test_a_proposal_needs_a_customer() -> None:
    with pytest.raises(ValueError):
        action_desk.propose(session_store.create("en"), "limit_increase")


@pytest.mark.parametrize(
    ("text", "expected"),
    [("sim", True), ("yes please", True), ("pode", True), ("confirmo", True),
     ("ok", False), ("sim?", False), ("sim, 9 mil", False), ("no", False), ("", False)],
)  # fmt: skip
def test_explicit_yes(text: str, expected: bool) -> None:
    assert Turn(text, session_store.create("pt-BR")).explicit_yes is expected
