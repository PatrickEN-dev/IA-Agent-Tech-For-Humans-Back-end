"""O acesso do assistente externo visto pelo cliente: criar, ver, revogar, e quando ele morre."""

import subprocess
import sys

import pytest
from sqlalchemy import text

from src.api.services import agent_access_service
from src.config import Settings, get_settings
from src.conversation.session import session_store
from src.db.session import session_scope
from src.mcp_server import transport_security
from src.models.domain import Client
from src.services.decision_service import DecisionService
from tests.agent_helpers import (
    MCP_URL,
    access,
    as_customer,
    assistant,
    grant,
    http,
    live,
    mcp_running,
    revoke,
)
from tests.conftest import ChatClient
from tests.credit_helpers import make_client
from tests.test_conversation_ux import authenticate, say, start


@pytest.fixture(autouse=True)
async def _mcp(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(get_settings(), "mcp_enabled", True)
    async with mcp_running():
        yield


async def answers(token: str | None) -> int:
    """O status que este token recebe. 200 quer dizer que ele ainda vale."""
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
    accept = {"Accept": "application/json, text/event-stream"}
    async with http(token) as transport:
        return (await transport.post(MCP_URL, json=body, headers=accept)).status_code


# ------------------------------------------------------------------- criar e ver


@pytest.mark.parametrize(
    "score, limit, outcome",
    [
        (720, "8000", "approved"),
        (720, "15000", "pending_review"),
        (560, "2000", "approved"),
        (350, "1000", None),
        (720, "1000000", None),
    ],
    ids=["room", "at the ceiling", "below 5000", "no review for this score", "past the review band"],
)
async def test_the_suggested_maximum_leaves_room_for_a_request(
    score: int, limit: str, outcome: str | None
) -> None:
    """Com R$ 5.000 para todos, o acesso de quem já tinha R$ 8.000 nascia sem poder pedir nada."""
    customer = await make_client(score=score, limit=limit)
    suggested = await agent_access_service.suggested_maximum(customer.cpf)
    if outcome is None:
        assert suggested is None
        return
    assert suggested is not None and suggested > customer.limite_atual
    asked = await DecisionService().simulate(customer.cpf, suggested)
    assert asked.outcome == outcome


async def test_the_token_is_shown_once_and_stored_as_a_hash(client: ChatClient) -> None:
    session_id = await authenticate(client)
    created = await grant(client, session_id, 9000)
    token = created.pop("token")
    assert await answers(token) == 200
    assert created["scopes"] == ["read", "propose"]
    assert created["max_amount"] == 9000.0 and created["calls"] == []
    assert created["url"] == "http://localhost:8000/mcp"

    seen = await access(client, session_id)
    assert "token" not in seen and seen["max_amount"] == 9000.0 and seen["expires_at"]
    async with session_scope() as session:
        rows = (await session.execute(text("SELECT * FROM agent_tokens"))).all()
    assert len(rows) == 1
    assert token not in str(rows) and live(client, session_id).id not in str(rows)


async def test_without_an_access_the_screen_can_still_offer_one(client: ChatClient) -> None:
    session_id = await authenticate(client)
    assert await access(client, session_id) == {
        "url": "http://localhost:8000/mcp", "scopes": ["read", "propose"],
        "country": "BR", "currency": "BRL", "max_amount": None, "suggested_max": 15000.0, "expires_at": None, "calls": [],
    }  # fmt: skip


@pytest.mark.parametrize("amount", [0, -1, 1_000_000.01, 0.001, "abc", None, True, [], "Infinity"])
async def test_a_maximum_that_is_not_money_is_refused(client: ChatClient, amount: object) -> None:
    session_id = await authenticate(client)
    body = {"session_id": session_id, "max_amount": amount}
    assert (await client.post("/agent-access", json=body)).status_code == 422
    assert (await access(client, session_id))["expires_at"] is None


async def test_only_a_signed_in_session_has_an_access(client: ChatClient) -> None:
    anonymous = {"X-Session-Id": await start(client)}
    unknown = {"X-Session-Id": "inventado-pelo-visitante"}
    for headers, expected in ((anonymous, 401), (unknown, 404), ({}, 404)):
        body = {"max_amount": 5000}
        assert (await client.post("/agent-access", json=body, headers=headers)).status_code == expected
        assert (await client.get("/agent-access", headers=headers)).status_code == expected
        assert (await client.delete("/agent-access", headers=headers)).status_code == expected


async def test_the_token_is_not_a_session(client: ChatClient, raw_client) -> None:
    """Quem tem o token não chega à conversa, onde se confirma, nem renova o próprio acesso."""
    session_id = await authenticate(client)
    token = (await grant(client, session_id))["token"]
    for headers in ({"X-Session-Id": token}, {"Authorization": f"Bearer {token}"}):
        assert (await raw_client.get("/unified/session", headers=headers)).status_code == 404
        assert (await raw_client.get("/agent-access", headers=headers)).status_code == 404
        body = {"max_amount": 900000}
        response = await raw_client.post("/agent-access", json=body, headers=headers)
        assert response.status_code == 404
    response = await raw_client.get("/credit/limit", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 401


# ------------------------------------------------------------------- quando acaba


async def test_a_new_access_replaces_the_old_one(client: ChatClient) -> None:
    session_id = await authenticate(client)
    old = (await grant(client, session_id, 5000))["token"]
    new = (await grant(client, session_id, 7000))["token"]
    assert (await answers(old), await answers(new)) == (401, 200)
    assert (await access(client, session_id))["max_amount"] == 7000.0


async def test_revoking_ends_it_at_once_and_only_for_its_owner(client: ChatClient) -> None:
    mine, theirs = await authenticate(client), await authenticate(client)
    my_token = (await grant(client, mine))["token"]
    their_token = (await grant(client, theirs))["token"]
    await revoke(client, mine)
    assert (await answers(my_token), await answers(their_token)) == (401, 200)
    assert (await access(client, mine))["expires_at"] is None
    assert (await access(client, theirs))["expires_at"] is not None
    # Revogar de novo não é erro: o que se queria já aconteceu.
    await revoke(client, mine)


async def _says_goodbye(client: ChatClient, session_id: str) -> None:
    await say(client, session_id, "tchau")


async def _leaves_by_the_button(client: ChatClient, session_id: str) -> None:
    headers = as_customer(client, session_id)
    assert (await client.delete("/unified/session", headers=headers)).status_code == 204


async def _restarts_the_demo(client: ChatClient, session_id: str) -> None:
    before = live(client, session_id).id
    response = await client.post("/unified/demo-reset", json={"session_id": session_id})
    # O id da sessão não muda aqui: o acesso cai porque era da cópia antiga.
    assert response.json()["session_id"] == before


async def _switches_persona(client: ChatClient, session_id: str) -> None:
    personas = (await client.get("/demo/personas")).json()["personas"]
    body = {"session_id": session_id, "persona_id": personas[-1]["id"]}
    assert (await client.post("/unified/demo-login", json=body)).status_code == 200


@pytest.mark.parametrize(
    "ending", [_says_goodbye, _leaves_by_the_button, _restarts_the_demo, _switches_persona]
)
async def test_the_access_ends_with_the_conversation(client: ChatClient, ending) -> None:
    session_id = await authenticate(client)
    token = (await grant(client, session_id))["token"]
    assert await answers(token) == 200
    await ending(client, session_id)
    assert await answers(token) == 401


async def test_the_access_belongs_to_one_conversation_of_the_customer(client: ChatClient) -> None:
    """A conta criada pelo visitante é a mesma em dois navegadores. O pedido vai para o certo."""
    customer = await make_client(score=750, limit="5000")
    first, second = await _signs_in(client, customer), await _signs_in(client, customer)
    token = (await grant(client, first))["token"]
    assert (await access(client, second))["expires_at"] is None
    async with assistant(token) as agent:
        await agent.call_tool("propose_limit_increase", {"new_limit": 9000})
    assert live(client, first).action is not None and live(client, second).action is None

    # Sair de uma derruba o acesso dela, mesmo com o cliente ainda identificado na outra.
    await say(client, first, "tchau")
    assert live(client, second).cpf == customer.cpf
    assert await answers(token) == 401
    # E voltar à mesma conta, na mesma aba, não o ressuscita.
    await say(client, first, customer.cpf)
    await say(client, first, "18/04/1988")
    assert live(client, first).cpf == customer.cpf
    assert await answers(token) == 401


async def _signs_in(client: ChatClient, customer: Client) -> str:
    session_id = await start(client)
    await say(client, session_id, customer.cpf)
    assert (await say(client, session_id, "18/04/1988"))["authenticated"]
    return session_id


@pytest.mark.parametrize("minutes", [31, 121])
async def test_the_access_expires_with_the_session(
    client: ChatClient, monkeypatch: pytest.MonkeyPatch, minutes: int
) -> None:
    session_id = await authenticate(client)
    token = (await grant(client, session_id))["token"]
    later = session_store.now() + minutes * 60
    if minutes > 120:
        # Conversando sem parar, o prazo absoluto ainda derruba os dois.
        live(client, session_id).last_activity = later
    monkeypatch.setattr(session_store, "now", lambda: later)
    assert await answers(token) == 401


async def test_the_assistant_does_not_keep_the_session_alive(client: ChatClient) -> None:
    """Se as chamadas contassem como atividade, um robô manteria a conta aberta sozinho."""
    session_id = await authenticate(client)
    token = (await grant(client, session_id))["token"]
    before = live(client, session_id).last_activity
    async with assistant(token) as agent:
        await agent.call_tool("get_credit_summary", {})
        await agent.call_tool("propose_limit_increase", {"new_limit": 9000})
    assert live(client, session_id).last_activity == before


# --------------------------------------------------------------------- desligado


@pytest.mark.parametrize(("method", "status"), [("GET", 204), ("POST", 404), ("DELETE", 404)])
async def test_switched_off_there_is_nothing_to_offer(
    client: ChatClient, monkeypatch: pytest.MonkeyPatch, method: str, status: int
) -> None:
    """A tela faz o GET em toda conversa, e um 404 aparecia como erro no console do site no ar."""
    session_id = await authenticate(client)
    monkeypatch.setattr(get_settings(), "mcp_enabled", False)
    body = {"max_amount": 5000} if method == "POST" else None
    headers = as_customer(client, session_id)
    response = await client.request(method, "/agent-access", json=body, headers=headers)
    assert response.status_code == status


def test_switched_off_is_the_default_and_the_package_is_not_imported() -> None:
    assert Settings.model_fields["mcp_enabled"].default is False
    code = (
        "import asyncio, sys\n"
        "from src.main import app, mcp_channel\n"
        "async def boot():\n"
        "    async with mcp_channel(app): pass\n"
        "asyncio.run(boot())\n"
        "assert not [m for m in sys.modules if m.split('.')[0] in ('mcp', 'mcp_types')]\n"
        "assert '/mcp' not in [getattr(r, 'path', '') for r in app.routes]\n"
    )
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr


@pytest.mark.parametrize(
    ("values", "url", "host"),
    [
        ({}, "http://localhost:8000/mcp", "localhost:8000"),
        ({"render_external_url": "https://x.onrender.com"}, "https://x.onrender.com/mcp", "x.onrender.com"),
        (
            {"render_external_url": "https://x.onrender.com", "mcp_public_url": "https://api.banco.example/"},
            "https://api.banco.example/mcp",
            "api.banco.example",
        ),
    ],
)  # fmt: skip
def test_the_public_address_is_an_allowed_host(values: dict, url: str, host: str) -> None:
    settings = Settings(
        _env_file=None, mcp_allowed_hosts="outro.example, ", cors_origins="*", **values
    )
    assert settings.mcp_url() == url
    security = transport_security(settings)
    assert security.allowed_hosts == [host, "outro.example"]
    # O "*" do CORS não libera página nenhuma: aqui a origem precisa ser citada.
    assert security.allowed_origins == []
