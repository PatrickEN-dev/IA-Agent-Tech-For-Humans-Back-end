"""As duas rotas do desafio que mudam crédito, `request_increase` e `interview/submit`.

O chat mostra um cartão e espera o sim. Estas rotas não têm cartão, então o sim vem no corpo: sem
`"confirm": true` elas dizem o que aconteceria e não gravam nada.
"""

from decimal import Decimal
from typing import Any

import pytest
from fastapi.dependencies.models import Dependant
from fastapi.routing import iter_route_contexts
from httpx import AsyncClient, Response
from sqlalchemy import select

from src.api.services import decision_service
from src.db.models import Base
from src.db.session import session_scope
from src.main import app
from src.models.domain import Client
from src.services.auth_service import AuthService, get_current_cpf
from tests.api_helpers import new_visitor
from tests.credit_helpers import answers, count_decisions, make_client, reload
from tests.test_api_session import SESSION_ROUTES

INCREASE, INTERVIEW = "/credit/request_increase", "/interview/submit"
PROFILE = {
    "renda_mensal": 20000,
    "tipo_emprego": "CLT",
    "despesas": 1000,
    "num_dependentes": 0,
    "tem_dividas": False,
}
# Toda rota que o token do cliente abre, com um pedido que ela aceita. Uma rota nova entra aqui.
TOKEN_ROUTES: dict[tuple[str, str], dict[str, Any]] = {
    ("GET", "/credit/limit"): {},
    ("GET", "/exchange"): {"params": {"from": "USD", "to": "BRL"}},
    ("POST", INCREASE): {"json": {"new_limit": 12000}},
    ("POST", INTERVIEW): {"json": PROFILE},
}
WRITES = [INCREASE, INTERVIEW]


def bearer(client: Client, language: str = "pt-BR") -> dict[str, str]:
    token = AuthService().create_token(client.cpf)
    return {"Authorization": f"Bearer {token}", "Accept-Language": language}


async def whole_database() -> dict[str, list[tuple[Any, ...]]]:
    """Todas as tabelas, e não só as de crédito: uma tabela nova já nasce conferida."""
    async with session_scope() as session:
        return {
            table.name: [tuple(row) for row in await session.execute(select(table))]
            for table in Base.metadata.sorted_tables
        }


def _asks_for_the_token(dependant: Dependant) -> bool:
    return any(
        inner.call is get_current_cpf or _asks_for_the_token(inner)
        for inner in dependant.dependencies
    )


def test_no_token_route_is_missing_here() -> None:
    """Quem criar uma rota com `TokenCpf` e esquecer da lista é avisado por este teste."""
    opened = {
        (method, route.path.removeprefix("/api"))
        for route in iter_route_contexts(app.routes)
        if route.path.startswith("/api") and _asks_for_the_token(route.dependant)
        for method in route.methods
    }
    assert opened == set(TOKEN_ROUTES)


async def test_no_token_route_writes_without_a_confirmation(client: AsyncClient) -> None:
    customer = await make_client()
    before = await whole_database()
    assert before["clients"]

    for (method, path), request in TOKEN_ROUTES.items():
        response = await client.request(method, path, headers=bearer(customer), **request)
        assert response.status_code == 200, response.text
        assert await whole_database() == before, path


# O sim de cada uma está na própria chamada: quem analisa aprova o caso, e o cliente apaga a conta.
IS_THE_YES = {("POST", "/review/cases/{protocol}"), ("DELETE", "/me")}


async def test_no_session_route_moves_the_credit_by_itself(client: AsyncClient) -> None:
    """As rotas das telas podem registrar um pedido, mas nenhuma muda limite ou score sozinha."""
    visitor = await new_visitor()
    denied = (await decision_service.apply_increase(visitor.cpf, Decimal(90000))).decision
    called = [route for route in SESSION_ROUTES if route[:2] not in IS_THE_YES]
    assert len(called) == len(SESSION_ROUTES) - len(IS_THE_YES)
    for method, path, body in called:
        url = path.format(protocol=denied.protocol)
        response = await client.request(method, url, json=body, headers=visitor.headers)
        assert response.status_code == 200, response.text
        now = await reload(visitor.client)
        assert (now.limite_atual, now.score) == (8000, 720), path


@pytest.mark.parametrize("path", WRITES)
async def test_the_same_request_writes_once_it_is_confirmed(client: AsyncClient, path: str) -> None:
    """Sem isto, um pedido que nunca gravaria nada também passaria no teste acima."""
    customer = await make_client()
    body = {**TOKEN_ROUTES["POST", path]["json"], "confirm": True}
    before = await whole_database()
    response = await client.post(path, json=body, headers=bearer(customer))
    assert response.status_code == 200
    after = await whole_database()
    assert after["clients"] != before["clients"]
    assert len(after["limit_requests"]) == len(before["limit_requests"]) + 1


@pytest.mark.parametrize("path", WRITES)
@pytest.mark.parametrize("almost", ["true", "yes", 1, None])
async def test_only_a_json_true_confirms(client: AsyncClient, path: str, almost: object) -> None:
    customer = await make_client()
    body = {**TOKEN_ROUTES["POST", path]["json"], "confirm": almost}
    before = await whole_database()
    response = await client.post(path, json=body, headers=bearer(customer))
    assert response.status_code == 422
    assert await whole_database() == before


@pytest.mark.parametrize("path", WRITES)
async def test_a_repeated_confirmation_changes_nothing_more(client: AsyncClient, path: str) -> None:
    """Estas rotas não recebem chave de idempotência. A repetição fica registrada, e só isso."""
    customer = await make_client()
    body = {**TOKEN_ROUTES["POST", path]["json"], "confirm": True}

    async def confirm() -> tuple[Decimal, int]:
        assert (await client.post(path, json=body, headers=bearer(customer))).status_code == 200
        now = await reload(customer)
        return now.limite_atual, now.score

    assert await confirm() == await confirm()
    assert await count_decisions(customer.cpf) == 2


# ------------------------------------------------------------- a prévia diz a verdade


async def _twice(
    client: AsyncClient, customer: Client, path: str, body: dict[str, Any]
) -> tuple[dict[str, Any], dict[str, Any]]:
    """A prévia e, logo depois, a resposta do mesmo pedido confirmado."""

    async def post(**confirmation: object) -> Response:
        return await client.post(path, json={**body, **confirmation}, headers=bearer(customer))

    preview, done = await post(), await post(confirm=True)
    assert (preview.status_code, done.status_code) == (200, 200)
    return preview.json(), done.json()


@pytest.mark.parametrize(
    ("score", "limit", "requested", "outcome"),
    [
        (720, "8000", 12000, "approved"),
        (720, "8000", 8000, "already_covered"),
        (720, "8000", 20000, "pending_review"),
        (720, "8000", 90000, "denied"),
        (315, "1000", 5000, "denied"),
    ],
)
async def test_the_preview_of_an_increase_is_what_happens(
    client: AsyncClient, score: int, limit: str, requested: int, outcome: str
) -> None:
    customer = await make_client(score, limit)
    preview, done = await _twice(client, customer, INCREASE, {"new_limit": requested})

    assert (preview["status"], preview["expected_outcome"]) == ("needs_confirmation", outcome)
    assert (done["status"], done["expected_outcome"]) == (outcome, None)
    assert preview["protocol"] is None and done["protocol"].startswith("BA-")
    # A prévia mostra o limite de agora, que é o que se manda de volta em `seen_limit`.
    assert preview["current_limit"] == Decimal(limit)
    assert done["current_limit"] == (requested if outcome == "approved" else Decimal(limit))
    same = ("requested_limit", "max_limit_for_score", "offer_interview", "counter_offer")
    assert [preview[key] for key in same] == [done[key] for key in same]


async def test_the_preview_reads_like_the_card_in_both_languages(client: AsyncClient) -> None:
    customer = await make_client()

    async def message(amount: int, language: str) -> str:
        response = await client.post(
            INCREASE, json={"new_limit": amount}, headers=bearer(customer, language)
        )
        return response.json()["message"].replace("\xa0", " ")

    assert await message(12000, "pt-BR") == (
        "Aumentar seu limite de R$ 8.000,00 para R$ 12.000,00. "
        "O valor cabe no teto do seu score, então vale assim que você confirmar."
    )
    assert await message(20000, "en") == (
        "Ask the credit team to raise your limit from R$ 8,000.00 to R$ 20,000.00. "
        "The amount is above the R$ 15,000.00 I can approve on my own, so a person will review it. "
        "Your limit only changes if they approve."
    )


async def test_with_a_request_in_the_queue_the_preview_names_it(client: AsyncClient) -> None:
    customer = await make_client()
    waiting = (await decision_service.apply_increase(customer.cpf, Decimal(20000))).decision
    preview, done = await _twice(client, customer, INCREASE, {"new_limit": 21000})
    assert waiting.protocol in preview["message"]
    assert preview["message"] == done["message"]
    # Confirmar não abre um segundo pedido, e a prévia já não prometia um.
    assert await count_decisions(customer.cpf) == 1


@pytest.mark.parametrize(
    "profile",
    [
        PROFILE,
        {**PROFILE, "renda_mensal": 900, "tipo_emprego": "DESEMPREGADO", "tem_dividas": True},
        # Renda fora do comum: levanta um alerta, que também precisa aparecer antes do sim.
        {**PROFILE, "renda_mensal": 900000},
    ],
    ids=["up", "down", "flagged"],
)
@pytest.mark.parametrize("counts", [True, False], ids=["counts", "within_30_days"])
async def test_the_preview_of_an_interview_is_what_happens(
    client: AsyncClient, profile: dict[str, Any], counts: bool
) -> None:
    customer = await make_client(score=550, limit="1000")
    if not counts:
        await decision_service.apply_interview(customer.cpf, answers())
    score = (await reload(customer)).score
    preview, done = await _twice(client, customer, INTERVIEW, profile)

    assert preview["status"] == "needs_confirmation" and preview["protocol"] is None
    assert done["status"] == ("scored" if counts else "recorded_only")
    assert (preview["scored"], preview["previous_score"]) == (counts, score)
    assert (preview["new_score"] == score) is not counts
    same = ("previous_score", "new_score", "interview_score", "score_factors", "current_limit",
            "max_limit_for_score", "scored")  # fmt: skip
    assert [preview[key] for key in same] == [done[key] for key in same]
    # Quando conta, o prazo de 30 dias começa no sim, instantes depois da prévia.
    assert preview["next_interview_at"][:16] <= done["next_interview_at"][:16]


async def test_the_preview_of_an_interview_warns_before_the_yes(client: AsyncClient) -> None:
    customer = await make_client(score=550, limit="1000")
    preview, done = await _twice(client, customer, INTERVIEW, {**PROFILE, "renda_mensal": 900000})
    warning = "A renda declarada foge do comum."
    assert warning in preview["recommendation"] and warning in done["recommendation"]
    assert "R$ 900.000,00" in preview["recommendation"].replace("\xa0", " ")


# --------------------------------------------------------------- o limite que se viu


async def test_a_confirmation_for_another_limit_is_refused(client: AsyncClient) -> None:
    customer = await make_client()
    preview = await client.post(INCREASE, json={"new_limit": 15000}, headers=bearer(customer))
    confirmed = {"new_limit": 15000, "confirm": True, "seen_limit": preview.json()["current_limit"]}

    # O limite muda por outro caminho entre a leitura e o sim.
    await decision_service.apply_increase(customer.cpf, Decimal(12000))
    stale = await client.post(INCREASE, json=confirmed, headers=bearer(customer))
    assert (stale.status_code, stale.json()["detail"]["code"]) == (409, "limit_changed")
    assert (await reload(customer)).limite_atual == 12000
    assert await count_decisions(customer.cpf) == 1

    # Pedir a prévia de novo é o caminho de volta, mesmo com o número velho no corpo.
    again = await client.post(
        INCREASE, json={**confirmed, "confirm": False}, headers=bearer(customer)
    )
    confirmed["seen_limit"] = again.json()["current_limit"]
    done = await client.post(INCREASE, json=confirmed, headers=bearer(customer))
    assert (done.status_code, done.json()["status"]) == (200, "approved")
    assert (await reload(customer)).limite_atual == 15000
