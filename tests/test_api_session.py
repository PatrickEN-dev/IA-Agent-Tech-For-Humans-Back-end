"""Toda rota com dado de cliente exige a sessão dele e só enxerga a conta dele."""

from decimal import Decimal

import pytest
from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute
from httpx import AsyncClient

from src.api.conversation_routes import current_customer
from src.api.services import decision_service
from src.config import get_settings
from src.conversation.session import session_store
from src.main import app
from tests.api_helpers import new_visitor
from tests.credit_helpers import reload

# (método, rota, corpo). Uma rota nova com dado de cliente entra aqui e ganha todos os testes.
SESSION_ROUTES = [
    ("GET", "/decisions", None),
    ("GET", "/decisions/{protocol}", None),
    ("POST", "/decisions/{protocol}/review", {"reason": "Tenho renda nova"}),
    ("POST", "/credit/simulate", {"requested_limit": 9000}),
    ("GET", "/review/cases", None),
    ("POST", "/review/cases/{protocol}", {"decision": "approve", "reason": "Bom histórico"}),
    ("GET", "/me/data", None),
    ("DELETE", "/me", None),
]
IDS = [f"{method} {path}" for method, path, _ in SESSION_ROUTES]
every_session_route = pytest.mark.parametrize(("method", "path", "body"), SESSION_ROUTES, ids=IDS)


# Têm os próprios testes de isolamento: a resposta delas não é um recurso com protocolo.
TESTED_ELSEWHERE = ("/unified", "/agent-access")


def _asks_for_the_customer(dependant: Dependant) -> bool:
    return any(
        inner.call is current_customer or _asks_for_the_customer(inner)
        for inner in dependant.dependencies
    )


def test_no_session_route_is_missing_here() -> None:
    """Quem criar uma rota com `CurrentCustomer` e esquecer da lista é avisado por este teste."""
    routes = [route for route in app.routes if isinstance(route, APIRoute)]
    guarded = {
        (method, route.path.removeprefix("/api"))
        for route in routes
        if _asks_for_the_customer(route.dependant)
        for method in route.methods
    }
    listed = {(method, path) for method, path, _ in SESSION_ROUTES}
    assert {item for item in guarded if not item[1].startswith(TESTED_ELSEWHERE)} == listed


@every_session_route
async def test_unknown_session_is_404(client: AsyncClient, method, path, body) -> None:
    url = path.format(protocol="BA-2026-AAAAAA")
    for headers in ({}, {"X-Session-Id": ""}, {"X-Session-Id": "inventada"}):
        response = await client.request(method, url, json=body, headers=headers)
        assert (response.status_code, response.json()["detail"]) == (404, "Sessão não encontrada")


@every_session_route
async def test_expired_session_is_404(client: AsyncClient, method, path, body) -> None:
    visitor = await new_visitor()
    visitor.session.last_activity -= get_settings().session_ttl_minutes * 60 + 1
    url = path.format(protocol="BA-2026-AAAAAA")
    response = await client.request(method, url, json=body, headers=visitor.headers)
    assert (response.status_code, response.json()["detail"]) == (404, "Sessão não encontrada")


@every_session_route
async def test_session_without_a_customer_is_401(client: AsyncClient, method, path, body) -> None:
    url = path.format(protocol="BA-2026-AAAAAA")
    headers = {"X-Session-Id": session_store.create("en").id, "Accept-Language": "en"}
    response = await client.request(method, url, json=body, headers=headers)
    assert (response.status_code, response.json()["detail"]) == (401, "Please sign in to continue.")


@every_session_route
async def test_one_visitor_never_reaches_the_other(
    client: AsyncClient, method, path, body
) -> None:
    """Ana tem um caso em aberto. Bruno conhece o protocolo e tenta todas as rotas com ele."""
    ana = await new_visitor(cidade="Olinda", email="ana@example.com")
    bruno = await new_visitor(score=550, limit="3000")
    case = (await decision_service.apply_increase(ana.cpf, Decimal(20000))).decision
    before = (await reload(ana.client), await decision_service.list_decisions(ana.cpf))
    revision = ana.session.revision

    url = path.format(protocol=case.protocol)
    response = await client.request(method, url, json=body, headers=bruno.headers)

    if "{protocol}" in path:
        # A mesma resposta de um protocolo que nunca existiu.
        assert response.status_code == 404
        assert response.json()["detail"]["code"] == "decision_not_found"
    else:
        assert response.status_code in (200, 204)
        assert case.protocol not in response.text
        assert "Olinda" not in response.text and "ana@example.com" not in response.text
    assert (await reload(ana.client), await decision_service.list_decisions(ana.cpf)) == before
    # Nem a conversa dela recebe mensagem, nem a sessão dela cai.
    assert ana.session.revision == revision
    assert session_store.get(ana.session.id) is ana.session


@every_session_route
async def test_private_answers_are_not_cached(client: AsyncClient, method, path, body) -> None:
    """O cabeçalho da sessão não faz parte da chave de um cache comum."""
    visitor = await new_visitor()
    waiting = await decision_service.apply_increase(visitor.cpf, Decimal(20000))
    protocol = waiting.decision.protocol
    response = await client.request(
        method, path.format(protocol=protocol), json=body, headers=visitor.headers
    )
    assert response.status_code in (200, 204)
    assert response.headers["Cache-Control"] == "no-store"


async def test_a_cpf_in_the_request_is_ignored(client: AsyncClient) -> None:
    ana, bruno = await new_visitor(), await new_visitor()
    await decision_service.apply_increase(ana.cpf, Decimal(20000))
    for attempt in ({"cpf": ana.cpf}, {"visitor": ana.cpf}):
        listed = await client.get("/review/cases", params=attempt, headers=bruno.headers)
        assert listed.json() == {"items": []}
