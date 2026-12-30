"""Decisões, simulação e revisão pela API: o formato do contrato e o que cada recusa diz."""

import asyncio
from decimal import Decimal

import pytest
from httpx import AsyncClient

from src.api.services import decision_service, review_service
from src.config import get_settings
from src.conversation.session import session_store
from tests.api_helpers import Visitor, everything_stored, new_visitor
from tests.credit_helpers import answers, reload
from tests.test_credit_schemas import DECISION_KEYS

PROFILE = {
    "renda_mensal": 8000,
    "tipo_emprego": "CLT",
    "despesas": 2000,
    "num_dependentes": 0,
    "tem_dividas": False,
}


async def ask(visitor: Visitor, amount: int) -> str:
    result = await decision_service.apply_increase(visitor.cpf, Decimal(amount))
    return result.decision.protocol


# ------------------------------------------------------------------ leitura


async def test_list_is_newest_first_with_every_kind(client: AsyncClient) -> None:
    visitor = await new_visitor(score=550, limit="2000")
    first = await ask(visitor, 4000)
    await decision_service.apply_decrease(visitor.cpf, Decimal(1000))
    await decision_service.apply_interview(visitor.cpf, answers())

    items = (await client.get("/decisions", headers=visitor.headers)).json()["items"]
    assert [item["kind"] for item in items] == ["interview", "limit_decrease", "limit_increase"]
    assert all(item.keys() == DECISION_KEYS for item in items)
    assert items[-1]["protocol"] == first
    assert visitor.cpf not in str(items)


async def test_new_customer_has_an_empty_list(client: AsyncClient) -> None:
    visitor = await new_visitor()
    response = await client.get("/decisions", headers=visitor.headers)
    assert (response.status_code, response.json()) == (200, {"items": []})


async def test_decision_is_explained_in_the_language_of_the_reader(client: AsyncClient) -> None:
    visitor = await new_visitor(score=315, limit="500")
    url = f"/decisions/{await ask(visitor, 15000)}"
    portuguese = (await client.get(url, headers=visitor.speaking("pt-BR"))).json()
    english = (await client.get(url, headers=visitor.speaking("en"))).json()

    assert (portuguese["outcome"], portuguese["rule_id"]) == ("denied", "R4-ABOVE-CEILING")
    assert "R$ 1.000,00" in portuguese["reasons"][0]["text"]
    assert "R$ 1,000.00" in english["reasons"][0]["text"]
    # Muda a frase, e nunca o fato.
    for key in DECISION_KEYS - {"reasons", "factors", "counterfactuals"}:
        assert portuguese[key] == english[key], key


async def test_money_is_a_number(client: AsyncClient) -> None:
    visitor = await new_visitor(score=315, limit="500")
    result = await decision_service.apply_increase(visitor.cpf, Decimal("1500.50"))
    body = (
        await client.get(f"/decisions/{result.decision.protocol}", headers=visitor.headers)
    ).json()
    assert (body["requested"], body["limit_before"], body["ceiling"]) == (1500.5, 500.0, 1000.0)


@pytest.mark.parametrize("typed", ["{0}", " {0} "])
async def test_protocol_can_be_typed_by_hand(client: AsyncClient, typed) -> None:
    visitor = await new_visitor()
    protocol = await ask(visitor, 20000)
    url = "/decisions/" + typed.format(protocol.lower())
    assert (await client.get(url, headers=visitor.headers)).json()["protocol"] == protocol


# ---------------------------------------------------------------- simulação


async def test_simulation_matches_the_real_decision_and_writes_nothing(
    client: AsyncClient,
) -> None:
    visitor = await new_visitor(score=550, limit="3000")
    before = await everything_stored()
    body = (
        await client.post(
            "/credit/simulate",
            json={"requested_limit": 8000, "profile": PROFILE},
            headers=visitor.headers,
        )
    ).json()
    assert await everything_stored() == before

    await decision_service.apply_interview(visitor.cpf, answers("8000", "CLT", "2000"))
    real = (await decision_service.apply_increase(visitor.cpf, Decimal(8000))).decision
    assert (body["score_now"], body["score_after"]) == (550, real.score_before)
    assert (body["ceiling_now"], body["ceiling_after"]) == (5000.0, float(real.ceiling))
    assert body["outcome"] == real.outcome


async def test_simulation_without_a_question_shows_where_the_customer_is(
    client: AsyncClient,
) -> None:
    visitor = await new_visitor(score=315, limit="500")
    body = (await client.post("/credit/simulate", json={}, headers=visitor.headers)).json()
    assert body["outcome"] is None
    assert body["score_now"] == body["score_after"] == 315
    assert body["factors"] == []
    assert body["next_band"] == {"score": 400, "limit": 3000.0, "points_missing": 85}
    assert body["best_case"] == {"score": 549, "ceiling": 5000.0}


@pytest.mark.parametrize(
    ("score", "limit", "ends_at"), [(720, "8000", 22500.0), (600, "1000", 12000.0), (599, "1000", None)]
)
async def test_where_human_review_ends(client: AsyncClient, score, limit, ends_at) -> None:
    """A régua da tela vai até aqui, e a política tem de concordar com ela centavo por centavo."""
    visitor = await new_visitor(score=score, limit=limit)
    edge = Decimal(str(ends_at or 7500))
    for amount, outcome in ((edge, "pending_review" if ends_at else "denied"), (edge + 1, "denied")):
        body = {"requested_limit": float(amount)}
        simulated = await client.post("/credit/simulate", json=body, headers=visitor.headers)
        assert simulated.json()["review_limit"] == ends_at
        assert simulated.json()["outcome"] == outcome
    decision = await client.get(f"/decisions/{await ask(visitor, 90000)}", headers=visitor.headers)
    assert decision.json()["review_limit"] == ends_at


async def test_review_limit_follows_the_simulated_score(client: AsyncClient) -> None:
    """Com 550 nada vai para análise. Com 690, o score destas respostas, vai até 12.000."""
    visitor = await new_visitor(score=550, limit="3000")
    limits = []
    for profile in (None, {**PROFILE, "despesas": 500}):
        body = {"requested_limit": 12000, "profile": profile}
        answer = await client.post("/credit/simulate", json=body, headers=visitor.headers)
        limits.append((answer.json()["outcome"], answer.json()["review_limit"]))
    assert limits == [("denied", None), ("pending_review", 12000.0)]


async def test_simulation_answers_in_the_language_of_the_body(client: AsyncClient) -> None:
    """A tela em inglês em um navegador em português: quem manda é a tela."""
    visitor = await new_visitor(score=315, limit="500")
    body = (
        await client.post(
            "/credit/simulate",
            json={"requested_limit": 15000, "locale": "en"},
            headers=visitor.speaking("pt-BR"),
        )
    ).json()
    assert body["counterfactuals"][0]["text"].startswith("A request for up to R$ 1,000.00")


@pytest.mark.parametrize(
    "payload",
    [
        {"requested_limit": 0},
        {"requested_limit": -1},
        {"requested_limit": 1000.001},
        {"requested_limit": 1_000_001},
        {"requested_limit": "Infinity"},
        {"profile": {**PROFILE, "renda_mensal": -1}},
        {"profile": {**PROFILE, "tipo_emprego": "ASTRONAUTA"}},
        {"profile": {"renda_mensal": 1000}},
        {"locale": "fr"},
    ],
)
async def test_simulation_refuses_what_is_not_an_amount(client: AsyncClient, payload) -> None:
    visitor = await new_visitor()
    response = await client.post("/credit/simulate", json=payload, headers=visitor.headers)
    assert response.status_code == 422


# ------------------------------------------------------------- pedir revisão


async def test_customer_contests_a_denial_and_the_analyst_sees_it(client: AsyncClient) -> None:
    visitor = await new_visitor(score=315, limit="500")
    protocol = await ask(visitor, 2000)
    response = await client.post(
        f"/decisions/{protocol}/review",
        json={"reason": "Comecei em um emprego novo"},
        headers=visitor.headers,
    )
    assert response.status_code == 200
    body = response.json()
    assert (body["protocol"], body["outcome"]) == (protocol, "pending_review")
    assert body["can_request_review"] is False

    cases = (await client.get("/review/cases", headers=visitor.headers)).json()["items"]
    assert [case["protocol"] for case in cases] == [protocol]
    assert {"label": "O que o cliente escreveu", "value": "Comecei em um emprego novo"} in cases[0][
        "dossier"
    ]


async def test_reason_and_body_are_optional(client: AsyncClient) -> None:
    for body in (None, {}, {"reason": None}):
        visitor = await new_visitor(score=315, limit="500")
        url = f"/decisions/{await ask(visitor, 2000)}/review"
        response = await client.post(url, json=body, headers=visitor.headers)
        assert (response.status_code, response.json()["outcome"]) == (200, "pending_review")


async def test_what_cannot_be_reviewed_says_why(client: AsyncClient) -> None:
    visitor = await new_visitor()
    approved = await ask(visitor, 10000)
    response = await client.post(
        f"/decisions/{approved}/review", json={"locale": "en"}, headers=visitor.speaking("pt-BR")
    )
    assert response.status_code == 409
    # O erro também sai no idioma que o corpo pediu.
    assert response.json()["detail"] == {
        "code": "review_not_allowed",
        "message": "This decision can't be sent to human review.",
    }


# ------------------------------------------------------------ mesa do analista


async def decide(
    client: AsyncClient, visitor: Visitor, protocol: str, decision: str = "approve", **body: object
):
    payload = {"decision": decision, "reason": "Cliente antiga, sem atraso", **body}
    return await client.post(f"/review/cases/{protocol}", json=payload, headers=visitor.headers)


async def test_approval_changes_the_limit_and_leaves_the_queue(client: AsyncClient) -> None:
    visitor = await new_visitor()
    protocol = await ask(visitor, 20000)

    waiting = (await client.get("/review/cases", headers=visitor.headers)).json()["items"][0]
    assert waiting.keys() == DECISION_KEYS | {"customer_name", "dossier", "authority"}
    assert (waiting["customer_name"], waiting["authority"]) == ("Fernanda Teste", 45000.0)

    response = await decide(client, visitor, protocol)
    assert response.status_code == 200
    body = response.json()
    assert (body["outcome"], body["decided_by"]) == ("approved", "analyst")
    assert (body["limit_after"], body["analyst_reason"]) == (20000.0, "Cliente antiga, sem atraso")
    assert (await reload(visitor.client)).limite_atual == 20000
    assert (await client.get("/review/cases", headers=visitor.headers)).json() == {"items": []}


async def test_rejection_keeps_the_limit(client: AsyncClient) -> None:
    visitor = await new_visitor()
    body = (await decide(client, visitor, await ask(visitor, 20000), "reject")).json()
    assert (body["outcome"], body["limit_after"]) == ("denied", 8000.0)
    assert (await reload(visitor.client)).limite_atual == 8000


@pytest.mark.parametrize(
    ("decision", "outcome", "said"),
    [
        ("approve", "approved", "your limit went from R$ 8,000.00 to R$ 20,000.00."),
        ("reject", "denied", "did not approve it. Your limit is still R$ 8,000.00."),
    ],
)
async def test_answer_arrives_in_the_chat(client: AsyncClient, decision, outcome, said) -> None:
    """O cliente espera a resposta na conversa, no idioma dela, e não no da mesa do analista."""
    visitor = await new_visitor(locale="en")
    protocol = await ask(visitor, 20000)
    revision = visitor.session.revision
    await decide(client, visitor, protocol, decision, locale="pt-BR")

    message = visitor.session.messages[-1]
    assert message.role == "assistant"
    assert said in message.content
    assert "Cliente antiga, sem atraso" in message.content and protocol in message.content
    assert (message.decision.protocol, message.decision.outcome) == (protocol, outcome)
    # É a revisão que faz a tela perceber que há mensagem nova.
    assert visitor.session.revision == revision + 1


async def test_answer_never_lands_in_the_conversation_of_another_customer(
    client: AsyncClient,
) -> None:
    """O visitante trocou de persona na mesma sessão enquanto a decisão era gravada."""
    visitor = await new_visitor()
    protocol = await ask(visitor, 20000)
    other = await new_visitor()
    async with visitor.session.lock:
        deciding = asyncio.create_task(decide(client, visitor, protocol))
        while (await reload(visitor.client)).limite_atual != 20000:
            await asyncio.sleep(0.01)
        visitor.session.start_over()
        visitor.session.identify(other.cpf, other.client.nome, ())
    assert (await deciding).status_code == 200
    assert visitor.session.messages == []


async def test_answer_waits_for_the_turn_in_progress(client: AsyncClient) -> None:
    """Sem a espera, ela cairia entre a pergunta do cliente e a resposta do assistente."""
    visitor = await new_visitor()
    protocol = await ask(visitor, 20000)
    async with visitor.session.lock:
        deciding = asyncio.create_task(decide(client, visitor, protocol))
        while (await reload(visitor.client)).limite_atual != 20000:
            await asyncio.sleep(0.01)
        await asyncio.sleep(0.05)
        assert visitor.session.messages == []
    assert (await deciding).status_code == 200
    assert len(visitor.session.messages) == 1


async def test_refused_decision_says_nothing_in_the_chat(client: AsyncClient) -> None:
    visitor = await new_visitor()
    protocol = await ask(visitor, 20000)
    assert (await decide(client, visitor, protocol, reason="...")).status_code == 422
    assert visitor.session.messages == []


async def test_two_analysts_at_once_change_the_limit_once(client: AsyncClient) -> None:
    visitor = await new_visitor()
    protocol = await ask(visitor, 20000)
    responses = await asyncio.gather(
        decide(client, visitor, protocol), decide(client, visitor, protocol, "reject")
    )
    assert sorted(response.status_code for response in responses) == [200, 409]
    refused = next(response for response in responses if response.status_code == 409)
    assert refused.json()["detail"]["code"] == "already_decided"
    assert len(visitor.session.messages) == 1


async def test_second_decision_is_409_already_decided(client: AsyncClient) -> None:
    visitor = await new_visitor()
    protocol = await ask(visitor, 20000)
    assert (await decide(client, visitor, protocol, "reject")).status_code == 200
    response = await decide(client, visitor, protocol, locale="en")
    assert response.status_code == 409
    assert response.json()["detail"] == {
        "code": "already_decided",
        "message": "This request is already closed.",
    }
    assert (await reload(visitor.client)).limite_atual == 8000


async def test_analyst_has_a_ceiling_too(client: AsyncClient) -> None:
    """Contestar uma recusa não pode liberar qualquer valor: a alçada é de três tetos."""
    visitor = await new_visitor(score=315, limit="500")
    protocol = await ask(visitor, 15000)
    await review_service.request_review(visitor.cpf, protocol)
    response = await decide(client, visitor, protocol)
    assert response.status_code == 409
    detail = response.json()["detail"]
    assert detail["code"] == "above_authority"
    assert "R$ 3.000,00" in detail["message"]
    # O caso continua aberto: recusar ainda é possível.
    assert (await decide(client, visitor, protocol, "reject")).status_code == 200


@pytest.mark.parametrize("reason", ["", "   ", "...", "x" * 501])
async def test_decision_needs_a_readable_reason(client: AsyncClient, reason) -> None:
    visitor = await new_visitor()
    protocol = await ask(visitor, 20000)
    response = await decide(client, visitor, protocol, reason=reason)
    assert response.status_code == 422
    assert response.json()["detail"]["code"].startswith("review_reason_")
    assert (await reload(visitor.client)).limite_atual == 8000


@pytest.mark.parametrize("body", [{}, {"decision": "approve"}, {"decision": "maybe", "reason": "x"}])
async def test_incomplete_decision_is_422(client: AsyncClient, body) -> None:
    visitor = await new_visitor()
    url = f"/review/cases/{await ask(visitor, 20000)}"
    response = await client.post(url, json=body, headers=visitor.headers)
    assert response.status_code == 422


async def test_review_does_not_exist_outside_the_demo(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Sem a tela do analista, aceitar uma contestação seria prometer uma resposta."""
    visitor = await new_visitor()
    protocol = await ask(visitor, 20000)
    monkeypatch.setattr(get_settings(), "demo_mode", False)
    assert (await client.get("/review/cases", headers=visitor.headers)).status_code == 404
    assert (await decide(client, visitor, protocol)).status_code == 404
    contested = await client.post(f"/decisions/{protocol}/review", headers=visitor.headers)
    assert contested.status_code == 404
    # A decisão continua sendo do cliente.
    assert (await client.get("/decisions", headers=visitor.headers)).status_code == 200


# --------------------------------------------------------------- de ponta a ponta


async def test_two_visitors_of_one_persona_from_the_login_to_the_answer(
    client: AsyncClient,
) -> None:
    """Só HTTP: dois visitantes entram como a mesma persona, e só um pede e decide."""
    persona = next(
        item
        for item in (await client.get("/demo/personas")).json()["personas"]
        if item["goal_code"] == "review"
    )
    login = {"persona_id": persona["id"], "locale": "en"}
    ana, bruno = [
        {"X-Session-Id": (await client.post("/unified/demo-login", json=login)).json()["session_id"]}
        for _ in range(2)
    ]
    # O pedido entra pelo serviço: a conversa até ele é assunto dos testes do chat.
    cpf = session_store.get(ana["X-Session-Id"]).cpf
    protocol = (await decision_service.apply_increase(cpf, Decimal(20000))).decision.protocol

    assert (await client.get("/review/cases", headers=bruno)).json() == {"items": []}
    body = {"decision": "approve", "reason": "Good payment history"}
    url = f"/review/cases/{protocol}"
    assert (await client.post(url, json=body, headers=bruno)).status_code == 404
    assert (await client.post(url, json=body, headers=ana)).status_code == 200

    last = (await client.get("/unified/session", headers=ana)).json()["messages"][-1]
    assert "Good payment history" in last["content"]
    assert (last["decision"]["protocol"], last["decision"]["outcome"]) == (protocol, "approved")

    assert (await client.get("/decisions", headers=bruno)).json() == {"items": []}
    limits = [
        (await client.get("/me/data", headers=who)).json()["profile"]["current_limit"]
        for who in (ana, bruno)
    ]
    assert limits == [20000.0, persona["limite_atual"]]
