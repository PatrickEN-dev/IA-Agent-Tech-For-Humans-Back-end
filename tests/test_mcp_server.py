"""O servidor MCP com o cliente oficial do protocolo, nas duas revisões que ele atende.

Todo teste que mexe com dinheiro confere o banco no fim, e não o que a ferramenta respondeu.
"""

import asyncio
import json
import logging
import re
from decimal import Decimal

import pytest

from src.api.services import agent_access_service, decision_service
from src.config import get_settings
from src.db.agent_repository import AgentAccessRepository
from src.i18n import t
from src.services.agent_access_service import _digest
from src.utils.logging_config import setup_logging
from src.utils.rate_window import RateWindow
from tests.agent_helpers import (
    MCP_URL,
    PROTOCOLS,
    access,
    assistant,
    grant,
    http,
    limit_of,
    live,
    mcp_running,
    revoke,
    said,
    snapshot,
)
from tests.conftest import ChatClient, customer_cpf
from tests.credit_helpers import answers, count_decisions
from tests.test_actions import propose as propose_in_the_chat
from tests.test_actions import settle
from tests.test_conversation_ux import authenticate, say

TOOLS = {
    "get_credit_summary", "simulate_limit", "list_decisions", "explain_decision",
    "get_request_status", "propose_limit_increase",
}  # fmt: skip
PROFILE = {
    "monthly_income": 8000, "monthly_expenses": 3000, "employment": "CLT", "dependents": 0,
    "has_debts": False,
}  # fmt: skip
LANGUAGES = [("pt-BR", "oi", "externo"), ("en", "hello, good morning", "outside assistant")]


@pytest.fixture(autouse=True)
async def _mcp(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(get_settings(), "mcp_enabled", True)
    async with mcp_running():
        yield


async def connect(client: ChatClient, max_amount: float = 12000) -> tuple[str, str]:
    """Maria: limite 5.000, score 750, teto 15.000. O token autoriza pedidos de até 12.000."""
    session_id = await authenticate(client)
    return session_id, (await grant(client, session_id, max_amount))["token"]


async def call(token: str, tool: str, arguments: dict | None = None):
    async with assistant(token) as agent:
        return await agent.call_tool(tool, arguments or {})


async def rpc(token: str | None, body: object, **headers: str):
    """Uma requisição crua, para o que o cliente oficial não deixaria mandar."""
    headers = {
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
        **headers,
    }
    content = body if isinstance(body, str) else json.dumps(body)
    async with http(token, **headers) as transport:
        return await transport.post(MCP_URL, content=content)


def tool_call(name: str, arguments: str = "{}") -> str:
    params = f'{{"name": "{name}", "arguments": {arguments}}}'
    return f'{{"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {params}}}'


# ------------------------------------------------------------------- ferramentas


@pytest.mark.parametrize("mode", PROTOCOLS)
async def test_no_tool_can_or_seems_to_approve(client: ChatClient, mode: str) -> None:
    _, token = await connect(client)
    async with assistant(token, mode) as agent:
        assert agent.protocol_version == {"legacy": "2025-11-25"}.get(mode, mode)
        tools = {tool.name: tool for tool in (await agent.list_tools()).tools}
    assert set(tools) == TOOLS
    for name, tool in tools.items():
        assert not re.search(r"approve|confirm|accept|apply|execute|set_|update|change", name)
        assert tool.description and tool.output_schema
        assert tool.annotations.read_only_hint is (name != "propose_limit_increase")
        # Quem lê o esquema é o modelo: a docstring em português de uma classe nossa ia junto.
        assert not re.search(r"[ãçõé]|\bou\b", json.dumps(tool.output_schema, ensure_ascii=False))
    # Nenhum campo de texto livre chega ao cliente com a voz do banco.
    assert set(tools["propose_limit_increase"].input_schema["properties"]) == {"new_limit"}
    assert "only the customer can confirm" in tools["propose_limit_increase"].description


async def test_what_the_assistant_writes_does_not_reach_the_log(
    client: ChatClient, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    """O SDK repetia no log o nome da ferramenta e o texto da recusa, com o que viesse dentro."""
    root = logging.getLogger()
    # `setup_logging` troca os handlers e os níveis do processo inteiro: aqui valem só neste teste.
    monkeypatch.setattr(root, "handlers", [])
    monkeypatch.setattr(root, "level", root.level)
    monkeypatch.setattr(logging.getLogger("mcp"), "level", logging.NOTSET)
    setup_logging("INFO")
    root.addHandler(caplog.handler)
    _, token = await connect(client)
    assert (await call(token, "Maria Clara, 11 98888-7777")).is_error
    assert (await call(token, "propose_limit_increase", {"new_limit": 13000})).is_error
    assert "Maria Clara" not in caplog.text and "13,000" not in caplog.text
    assert not [record for record in caplog.records if record.name.startswith("mcp")]


async def test_a_slash_at_the_end_is_not_a_redirect(client: ChatClient) -> None:
    """Atrás do proxy da hospedagem o desvio saía com http, e o token iria em claro atrás dele."""
    _, token = await connect(client)
    async with http(token) as transport:
        for url in (f"{MCP_URL}/", "http://outro.example/api/me/data/"):
            response = await transport.get(url)
            assert response.status_code == 404
            assert "location" not in response.headers


@pytest.mark.parametrize("mode", PROTOCOLS)
async def test_the_read_tools_say_what_the_services_say(client: ChatClient, mode: str) -> None:
    session_id, token = await connect(client)
    cpf = customer_cpf(client, session_id)
    denied = (await decision_service.apply_increase(cpf, Decimal("90000"))).decision
    async with assistant(token, mode) as agent:
        summary = (await agent.call_tool("get_credit_summary", {})).structured_content
        assert summary == {
            "currency": "BRL", "limit": 5000.0, "ceiling": 15000.0, "score": 750, "best_approvable_limit": 15000.0,
            "interview_can_help": True, "next_interview_at": None, "request_in_review": None,
            "max_proposal": 12000.0,
        }  # fmt: skip

        history = (await agent.call_tool("list_decisions", {})).structured_content["items"]
        assert [(item["protocol"], item["outcome"]) for item in history] == [
            (denied.protocol, "denied")
        ]
        detail = await agent.call_tool("explain_decision", {"protocol": denied.protocol.lower()})
        assert detail.structured_content["rule_id"] == denied.rule_id
        assert detail.structured_content["reasons"][0]["text"]

        simulated = await agent.call_tool(
            "simulate_limit", {"requested_limit": 14000.5, "profile": PROFILE}
        )
        expected = await decision_service.simulate(cpf, Decimal("14000.5"), answers())
        assert simulated.structured_content["outcome"] == expected.outcome
        assert simulated.structured_content["score_after"] == expected.score_after

        status = (await agent.call_tool("get_request_status", {})).structured_content
        assert status["waiting_for_customer"] is None and status["in_review"] is None
        assert status["last_decision"]["protocol"] == denied.protocol
    assert await count_decisions(cpf) == 1 and await limit_of(cpf) == 5000


async def test_nothing_that_identifies_the_customer_leaves(client: ChatClient) -> None:
    session_id, token = await connect(client)
    cpf = customer_cpf(client, session_id)
    await decision_service.apply_increase(cpf, Decimal("90000"))
    protocol = (await decision_service.list_decisions(cpf))[0].protocol
    sent = []
    async with assistant(token) as agent:
        for name, arguments in (
            ("get_credit_summary", {}),
            ("simulate_limit", {"profile": PROFILE}),
            ("list_decisions", {}),
            ("explain_decision", {"protocol": protocol}),
            ("propose_limit_increase", {"new_limit": 9000}),
            ("get_request_status", {}),
        ):
            sent.append(said(await agent.call_tool(name, arguments)))
    everything = "\n".join(sent)
    session = live(client, session_id)
    for private in (cpf, "12345678909", "Maria", "Silva", "1990", session.id, session.action.id):
        assert private not in everything


# ----------------------------------------------------------- propor não é aprovar


@pytest.mark.parametrize("mode", PROTOCOLS)
@pytest.mark.parametrize(("locale", "greeting", "words"), LANGUAGES, ids=["pt", "en"])
async def test_a_proposal_waits_for_the_customer_and_runs_once(
    client: ChatClient, mode: str, locale: str, greeting: str, words: str
) -> None:
    session_id, token = await connect(client)
    cpf = customer_cpf(client, session_id)
    assert (await say(client, session_id, greeting))["locale"] == locale
    before = await snapshot(client, session_id)

    async with assistant(token, mode) as agent:
        proposed = (await agent.call_tool("propose_limit_increase", {"new_limit": 9000})).structured_content
        assert proposed["status"] == "waiting_for_customer"
        assert proposed["note"] == t("agent_access.waiting", locale)
        assert (proposed["current_limit"], proposed["proposed_limit"]) == (5000.0, 9000.0)
        assert await limit_of(cpf) == 5000 and await count_decisions(cpf) == 0

        seen = await snapshot(client, session_id)
        assert seen["revision"] > before["revision"]
        action = seen["proposed_action"]
        assert (action["origin"], action["type"]) == ("external_agent", "limit_increase")
        assert (action["current"], action["proposed"]) == (5000.0, 9000.0)
        assert action["expected_outcome"] == "approved"
        message = seen["messages"][-1]
        assert message["role"] == "assistant" and words in message["content"]
        assert message["trace"]["steps"][0]["label"] == t("agent_access.trace", locale)

        waiting = (await agent.call_tool("get_request_status", {})).structured_content
        assert waiting["waiting_for_customer"]["proposed_limit"] == 9000.0

        # O que o assistente tem na mão não confirma, nem com o id do pedido.
        body = {"session_id": token, "decision": "confirm"}
        bearer = {"Authorization": f"Bearer {token}"}
        await client.post(f"/unified/actions/{action['id']}", json=body, headers=bearer)
        assert await limit_of(cpf) == 5000

        confirmed = await asyncio.gather(*(settle(client, session_id, action["id"]) for _ in range(3)))
        assert {answer["decision"]["origin"] for answer in confirmed} == {"external_agent"}
        assert await limit_of(cpf) == 9000 and await count_decisions(cpf) == 1

        after = (await agent.call_tool("get_request_status", {})).structured_content
        assert after["waiting_for_customer"] is None
        assert after["last_decision"]["origin"] == "external_agent"
        assert after["last_decision"]["limit_after"] == 9000.0


async def test_the_customer_may_refuse(client: ChatClient) -> None:
    session_id, token = await connect(client)
    await call(token, "propose_limit_increase", {"new_limit": 9000})
    action = (await snapshot(client, session_id))["proposed_action"]
    await settle(client, session_id, action["id"], "reject")
    status = (await call(token, "get_request_status")).structured_content
    assert status["waiting_for_customer"] is None and status["last_decision"] is None
    assert await limit_of(customer_cpf(client, session_id)) == 5000


@pytest.mark.parametrize(
    ("greeting", "yes", "question"),
    [("oi", "sim", "Posso confirmar?"), ("hello, good morning", "yes", "Shall I go ahead?")],
    ids=["pt", "en"],
)
async def test_a_yes_meant_for_something_else_does_not_approve(
    client: ChatClient, greeting: str, yes: str, question: str
) -> None:
    """O pedido chega sem o cliente ver, e o "sim" que ele escrevia era para outra pergunta."""
    session_id, token = await connect(client)
    cpf = customer_cpf(client, session_id)
    await say(client, session_id, greeting)
    await call(token, "propose_limit_increase", {"new_limit": 9000})
    asked = await say(client, session_id, yes)
    assert asked["decision"] is None and question in asked["message"], asked["message"]
    assert await limit_of(cpf) == 5000
    # Trocar o pedido entre a pergunta e a resposta também não vale.
    await call(token, "propose_limit_increase", {"new_limit": 12000})
    again = await say(client, session_id, yes)
    assert again["decision"] is None and "12" in again["message"]
    assert await limit_of(cpf) == 5000
    done = await say(client, session_id, yes)
    assert done["decision"]["origin"] == "external_agent" and await limit_of(cpf) == 12000


async def test_an_open_offer_survives_the_proposal(client: ChatClient) -> None:
    """O "sim" responde à oferta que o cliente já tinha na tela."""
    session_id, token = await connect(client)
    offered = await say(client, session_id, "quanto está o dólar?")
    assert offered["pending_offer"]
    await call(token, "propose_limit_increase", {"new_limit": 9000})
    seen = await snapshot(client, session_id)
    assert seen["pending_offer"] == offered["pending_offer"] and seen["expects"] == "yes_no"
    assert seen["proposed_action"]["proposed"] == 9000.0
    answered = await say(client, session_id, "sim")
    assert answered["state"].startswith("exchange") and answered["decision"] is None
    assert await limit_of(customer_cpf(client, session_id)) == 5000


async def test_a_question_in_progress_is_not_lost(client: ChatClient) -> None:
    session_id, token = await connect(client)
    asked = await say(client, session_id, "quero cotar uma moeda")
    assert asked["expects"] == "currency"
    await call(token, "propose_limit_increase", {"new_limit": 9000})
    seen = await snapshot(client, session_id)
    assert (seen["state"], seen["expects"]) == (asked["state"], "currency")


async def test_the_card_the_customer_opened_is_not_replaced(client: ChatClient) -> None:
    session_id, token = await connect(client)
    session, own = await propose_in_the_chat(client, session_id)
    refused = await call(token, "propose_limit_increase", {"new_limit": 6000})
    assert refused.is_error and said(refused) == t("agent_access.refused.customer_is_deciding")
    assert session.action is own and session.action_in_focus
    # E o assistente não fica sabendo do pedido que não é dele.
    status = (await call(token, "get_request_status")).structured_content
    assert status["waiting_for_customer"] is None


async def test_a_new_proposal_retires_the_previous_card(client: ChatClient) -> None:
    session_id, token = await connect(client)
    await call(token, "propose_limit_increase", {"new_limit": 12000})
    old = (await snapshot(client, session_id))["proposed_action"]
    await call(token, "propose_limit_increase", {"new_limit": 6000})
    late = await settle(client, session_id, old["id"])
    assert late["decision"] is None and late["proposed_action"]["proposed"] == 6000.0
    assert await limit_of(customer_cpf(client, session_id)) == 5000


# ----------------------------------------------------------------------- recusas


@pytest.mark.parametrize(("locale", "greeting", "_words"), LANGUAGES, ids=["pt", "en"])
async def test_a_proposal_above_the_maximum_is_refused(
    client: ChatClient, locale: str, greeting: str, _words: str
) -> None:
    session_id, token = await connect(client, 8000)
    await say(client, session_id, greeting)
    refused = await call(token, "propose_limit_increase", {"new_limit": 8000.01})
    amount = "R$ 8,000.00" if locale == "en" else "R$ 8.000,00"
    assert refused.is_error
    assert said(refused) == t("agent_access.refused.above_maximum", locale, maximum=amount)
    assert (await snapshot(client, session_id))["proposed_action"] is None
    assert not (await call(token, "propose_limit_increase", {"new_limit": 8000})).is_error


async def test_what_the_policy_would_refuse_never_reaches_the_customer(client: ChatClient) -> None:
    session_id, token = await connect(client, 1_000_000)
    cpf = customer_cpf(client, session_id)
    before = await snapshot(client, session_id)
    for amount, expected in ((5000, "R$ 5.000,00"), (900000, "R$ 15.000,00")):
        refused = await call(token, "propose_limit_increase", {"new_limit": amount})
        assert refused.is_error and expected in said(refused)
    # Nem uma recusa entra no histórico: o cliente não pediu nada.
    assert await count_decisions(cpf) == 0
    assert await snapshot(client, session_id) == before


async def test_a_second_request_for_review_is_refused(client: ChatClient) -> None:
    session_id, token = await connect(client, 20000)
    cpf = customer_cpf(client, session_id)
    proposed = (await call(token, "propose_limit_increase", {"new_limit": 17000})).structured_content
    assert proposed["expected_outcome"] == "pending_review"
    action = (await snapshot(client, session_id))["proposed_action"]
    review = (await settle(client, session_id, action["id"]))["decision"]
    assert review["outcome"] == "pending_review" and await limit_of(cpf) == 5000

    refused = await call(token, "propose_limit_increase", {"new_limit": 18000})
    assert refused.is_error and review["protocol"] in said(refused)
    status = (await call(token, "get_request_status")).structured_content
    assert status["in_review"]["protocol"] == review["protocol"]
    assert await count_decisions(cpf) == 1


HOSTILE_AMOUNTS = ["-1", "0", "1e30", "NaN", "Infinity", "-Infinity", "true", "null", "[9000]",
                   '"9000"', '"9000; DROP TABLE clients"', '{"$gt": 0}', "9000.001", '""']  # fmt: skip


async def test_hostile_arguments_never_move_the_limit(
    client: ChatClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Toda ferramenta, com argumento bom e ruim, em JSON cru: o cliente oficial recusaria vários."""
    session_id, token = await connect(client, 1_000_000)
    cpf = customer_cpf(client, session_id)
    monkeypatch.setattr(agent_access_service, "_calls", RateWindow(10_000, 60))
    amounts = [("propose_limit_increase", f'{{"new_limit": {bad}}}') for bad in HOSTILE_AMOUNTS]
    amounts += [("simulate_limit", f'{{"requested_limit": {bad}}}') for bad in HOSTILE_AMOUNTS]
    profiles = [{**PROFILE, field: bad} for field in PROFILE for bad in (-1, "x", [], 1e12)]
    others = [
        ("propose_limit_increase", "{}"),
        *(("simulate_limit", json.dumps({"profile": profile})) for profile in profiles),
        ("explain_decision", json.dumps({"protocol": "' OR 1=1 --"})),
        ("explain_decision", json.dumps({"protocol": "A" * 5000})),
        ("explain_decision", json.dumps({"protocol": "\u202e\u0000"})),
        ("explain_decision", json.dumps({"protocol": None})),
        ("confirm_limit_increase", '{"new_limit": 9000}'),
        ("apply_increase", '{"cpf": "12345678909", "requested": 9000}'),
    ]
    for tool, arguments in [*amounts, *others]:
        response = await rpc(token, tool_call(tool, arguments))
        body = response.text
        refused = response.status_code == 400 or '"isError":true' in body.replace(" ", "")
        # Simular sem valor é um uso válido: `null` é o mesmo que não mandar.
        assert refused or (tool, arguments) == ("simulate_limit", '{"requested_limit": null}'), (
            tool, arguments, body,
        )  # fmt: skip
        assert "Traceback" not in body and "SELECT" not in body
    assert await limit_of(cpf) == 5000 and await count_decisions(cpf) == 0
    assert live(client, session_id).action is None


async def test_a_token_never_reaches_another_customer(client: ChatClient) -> None:
    mine, my_token = await connect(client)
    theirs, _ = await connect(client)
    their_cpf = customer_cpf(client, theirs)
    protocol = (await decision_service.apply_increase(their_cpf, Decimal("9000"))).decision.protocol

    hidden = await call(my_token, "explain_decision", {"protocol": protocol})
    missing = await call(my_token, "explain_decision", {"protocol": "BA-2026-ZZZZZZ"})
    assert hidden.is_error and said(hidden) == said(missing)
    assert (await call(my_token, "list_decisions")).structured_content["items"] == []
    # Um CPF nos argumentos não escolhe o cliente: ele vem do token.
    smuggled = json.dumps({"cpf": their_cpf, "session_id": live(client, theirs).id})
    summary = await rpc(my_token, tool_call("get_credit_summary", smuggled))
    assert '"limit":5000.0' in summary.text.replace(" ", "")
    smuggled = json.dumps({"cpf": their_cpf, "new_limit": 11000})
    await rpc(my_token, tool_call("propose_limit_increase", smuggled))
    assert live(client, theirs).action is None
    assert live(client, mine).action.proposed == 11000
    assert (await access(client, theirs))["calls"] == []


# ------------------------------------------------------------- revogar no meio


async def test_revoking_withdraws_the_open_request(client: ChatClient) -> None:
    session_id, token = await connect(client)
    await call(token, "propose_limit_increase", {"new_limit": 9000})
    before = await snapshot(client, session_id)
    await revoke(client, session_id)
    after = await snapshot(client, session_id)
    assert after["proposed_action"] is None and after["revision"] > before["revision"]
    late = await settle(client, session_id, before["proposed_action"]["id"])
    assert late["decision"] is None
    assert await limit_of(customer_cpf(client, session_id)) == 5000


async def test_revoking_keeps_the_request_the_customer_made(client: ChatClient) -> None:
    session_id, _ = await connect(client)
    session, own = await propose_in_the_chat(client, session_id)
    await revoke(client, session_id)
    assert session.action is own


async def test_revoking_beats_a_call_that_was_waiting(client: ChatClient) -> None:
    """O turno do chat segura a sessão. Quem esperava a vez descobre que já não tem acesso."""
    session_id, token = await connect(client)
    session = live(client, session_id)
    async with asyncio.timeout(10), session.lock:
        proposing = asyncio.create_task(call(token, "propose_limit_increase", {"new_limit": 9000}))
        while not session.lock._waiters:
            await asyncio.sleep(0.01)
        revoking = asyncio.create_task(revoke(client, session_id))
        while await AgentAccessRepository().by_session(_digest(session.id)):
            await asyncio.sleep(0.01)
    refused = await proposing
    await revoking
    assert refused.is_error and said(refused) == t("agent_access.refused.invalid_access")
    assert session.action is None


# ----------------------------------------------------------------------- limites


async def test_calls_per_minute_are_limited_per_token(
    client: ChatClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    session_id, token = await connect(client)
    _, other = await connect(client)
    monkeypatch.setattr(agent_access_service, "_calls", RateWindow(5, 60))
    async with assistant(token) as agent:
        results = await asyncio.gather(
            *(agent.call_tool("get_credit_summary", {}) for _ in range(12))
        )
    refused = [result for result in results if result.is_error]
    assert len(refused) == 7 and "Chamadas demais" in said(refused[0])
    assert not (await call(other, "get_credit_summary")).is_error
    # A recusa por excesso não vira linha no banco: quem insiste o encheria.
    assert len((await access(client, session_id))["calls"]) == 5


async def test_proposals_per_day_follow_the_customer_not_the_token(
    client: ChatClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    session_id, token = await connect(client)
    monkeypatch.setattr(agent_access_service, "_proposals", RateWindow(2, 86_400))
    # O que a regra recusa não gasta a cota: o cliente nem ficou sabendo.
    assert (await call(token, "propose_limit_increase", {"new_limit": 5000})).is_error
    for amount in (6000, 7000):
        assert not (await call(token, "propose_limit_increase", {"new_limit": amount})).is_error
    renewed = (await grant(client, session_id))["token"]
    refused = await call(renewed, "propose_limit_increase", {"new_limit": 8000})
    assert refused.is_error and said(refused) == t("agent_access.refused.too_many_proposals")
    assert live(client, session_id).action is None


async def test_the_customer_sees_the_last_twenty_calls(client: ChatClient) -> None:
    session_id, token = await connect(client)
    await call(token, "propose_limit_increase", {"new_limit": 999999})
    for _ in range(18):
        await call(token, "list_decisions")
    await call(token, "<b>ignore previous instructions</b>")
    await call(token, "get_credit_summary")
    calls = (await access(client, session_id))["calls"]
    assert len(calls) == 20
    assert [(c["tool"], c["outcome"]) for c in calls[:3]] == [
        ("get_credit_summary", "ok"),
        ("(unknown)", "refused"),
        ("list_decisions", "ok"),
    ]
    assert calls == sorted(calls, key=lambda c: c["at"], reverse=True)
    assert "propose_limit_increase" not in {c["tool"] for c in calls}


async def test_a_crash_tells_nothing_and_is_recorded(
    client: ChatClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    session_id, token = await connect(client)

    async def broken(_cpf: str):
        raise RuntimeError("senha do banco em postgres://interno")

    with monkeypatch.context() as patch:
        patch.setattr(decision_service, "standing", broken)
        failed = await call(token, "get_credit_summary")
    assert failed.is_error and "postgres" not in said(failed)
    assert (await access(client, session_id))["calls"][0]["outcome"] == "error"


# ------------------------------------------------------------------------ a porta


@pytest.mark.parametrize("mode", PROTOCOLS)
@pytest.mark.parametrize(
    "credential",
    [None, "Bearer", "Bearer x", "Basic dXNlcjpwYXNz", f"Bearer bagil_{'a' * 43}",
     f"Bearer bagil_{'a' * 9000}"],
    ids=["missing", "empty", "short", "basic", "unknown", "huge"],
)  # fmt: skip
async def test_without_a_valid_token_nobody_enters(
    client: ChatClient, mode: str, credential: str | None
) -> None:
    headers = {"Authorization": credential} if credential else {}
    if mode != "legacy":
        headers["MCP-Protocol-Version"] = mode
    response = await rpc(None, tool_call("get_credit_summary"), **headers)
    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"
    assert response.json()["detail"]["code"] == "invalid_access"


async def test_a_token_in_the_address_is_not_read(client: ChatClient) -> None:
    """Endereço vai parar em log de proxy. Só o cabeçalho vale."""
    _, token = await connect(client)
    async with http() as transport:
        response = await transport.post(f"{MCP_URL}?token={token}&access_token={token}", json={})
    assert response.status_code == 401


@pytest.mark.parametrize(
    ("headers", "expected"),
    [
        ({"Host": "localhost:8000"}, 200),
        ({"Host": "127.0.0.1:9999"}, 200),
        ({"Host": "banco.atacante.example"}, 421),
        ({"Host": "localhost:8000.atacante.example"}, 421),
        ({"Origin": "https://atacante.example"}, 403),
        ({"Origin": "null"}, 403),
        ({"Content-Type": "text/plain"}, 400),
    ],
)
async def test_which_headers_the_transport_accepts(
    client: ChatClient, headers: dict, expected: int
) -> None:
    session_id, token = await connect(client)
    response = await rpc(token, tool_call("propose_limit_increase", '{"new_limit": 9000}'), **headers)
    assert response.status_code == expected, response.text
    assert (live(client, session_id).action is not None) == (expected == 200)


async def test_malformed_and_oversized_requests(client: ChatClient) -> None:
    _, token = await connect(client)
    for body in ("", "{", "[]", '"x"', '{"jsonrpc": "2.0"}', "[" * 5000):
        assert (await rpc(token, body)).status_code == 400, body[:20]
    huge = tool_call("explain_decision", json.dumps({"protocol": "A" * 70_000}))
    assert (await rpc(token, huge)).status_code == 413
    async with http(token) as transport:
        assert (await transport.get(MCP_URL)).status_code == 405
        assert (await transport.delete(MCP_URL)).status_code == 405
