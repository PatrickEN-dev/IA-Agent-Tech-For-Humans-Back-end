"""O país pelo HTTP: quem o manda, quem o esquece, e o que fica gravado de uma conta americana."""

from decimal import Decimal

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from src.db.models import ScoreEventModel
from src.db.session import session_scope
from src.main import app
from src.models.credit_schemas import DecisionView
from src.models.schemas import InterviewRequest
from src.services.decision_service import DecisionService
from src.utils.exceptions import InvalidProfile, SsnNotAccepted
from tests.api_helpers import new_visitor, sign_in
from tests.credit_helpers import answers, make_client
from tests.us_customers import DENISE, GRACE, open_account


@pytest.fixture
async def http():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test/api") as client:
        yield client


async def _post(http: AsyncClient, path: str, **body: object) -> dict:
    response = await http.post(f"/unified/{path}", json=body)
    assert response.status_code == 200, response.text
    return response.json()


def _where(answer: dict) -> tuple[str, str, str, str]:
    return tuple(answer[key] for key in ("country", "currency", "date_order", "expects"))


# ---------------------------------------------------------------- quem decide


@pytest.mark.parametrize("locale", ["pt-BR", "en"])
async def test_a_client_that_sends_no_country_is_in_brazil(http, locale) -> None:
    assert _where(await _post(http, "init", locale=locale)) == ("BR", "BRL", "dmy", "cpf")
    assert _where(await _post(http, "chat", message="oi", locale=locale))[:3] == ("BR", "BRL", "dmy")


async def test_the_order_of_the_date_follows_the_question(http) -> None:
    english = await _post(http, "init", locale="en", country="US")
    assert _where(english) == ("US", "USD", "mdy", "customer_id")
    portuguese = await _post(http, "init", locale="pt-BR", country="US")
    assert _where(portuguese) == ("US", "USD", "dmy", "customer_id")


async def test_the_country_only_counts_when_the_call_creates_the_session(http) -> None:
    opened = await _post(http, "init", locale="en")
    later = await _post(http, "chat", message="hello", session_id=opened["session_id"], country="US")
    assert later["country"] == "BR"
    # Sem sessão, a mensagem abre uma, e aí o país dela vale.
    assert (await _post(http, "chat", message="hello", country="US"))["country"] == "US"


async def test_a_country_we_do_not_serve_is_refused(http) -> None:
    assert (await http.post("/unified/init", json={"country": "FR"})).status_code == 422


async def test_entering_as_a_customer_brings_the_country_of_the_account(http) -> None:
    await open_account(GRACE)
    session = await _post(http, "init", locale="en", country="BR")
    entered = await _post(
        http, "demo-login", session_id=session["session_id"], persona_id=GRACE.client.cpf, country="US"
    )
    assert _where(entered)[:3] == ("US", "USD", "mdy")
    assert "$6,000.00" in entered["message"] and "R$" not in entered["message"]
    # A cópia particular tem um ID americano, e não um CPF.
    headers = {"X-Session-Id": entered["session_id"]}
    profile = (await http.get("/me/data", headers=headers)).json()["profile"]
    assert profile["cpf"].startswith("AG-****-")
    assert (profile["country"], profile["currency"]) == ("US", "USD")


async def test_the_personas_say_their_country_and_repeat_the_document(http) -> None:
    persona = (await http.get("/demo/personas")).json()["personas"][0]
    assert (persona["country"], persona["currency"]) == ("BR", "BRL")
    assert persona["document"] == persona["cpf"]
    assert persona["document_formatted"] == persona["cpf_formatado"]


# ------------------------------------------------------- a conta e a política


async def test_an_american_account_is_decided_by_the_american_policy() -> None:
    client, service = await open_account(DENISE), DecisionService()
    decided = (await service.apply_increase(client.cpf, Decimal(5000))).decision
    assert (decided.outcome, decided.policy_version) == ("denied", "US-2027.1")
    view = DecisionView.of(decided)
    assert (view.country, view.currency, view.ceiling) == ("US", "USD", 500)
    assert [reason.code for reason in view.principal_reasons] == [
        "history", "debts", "income", "self_employed",
    ]  # fmt: skip


async def test_nobody_asked_an_american_about_dependents(http) -> None:
    visitor = sign_in(await open_account(GRACE), "en")
    body = {"renda_mensal": 7400, "tipo_emprego": "FULL_TIME", "despesas": 4100, "tem_dividas": False}
    simulated = await http.post("/credit/simulate", json={"profile": body}, headers=visitor.headers)
    assert simulated.status_code == 200, simulated.text
    assert (simulated.json()["country"], simulated.json()["currency"]) == ("US", "USD")
    told = {**body, "num_dependentes": 0}
    refused = await http.post("/credit/simulate", json={"profile": told}, headers=visitor.headers)
    assert refused.status_code == 422
    async with session_scope() as stored:
        assert (await stored.scalars(select(ScoreEventModel.dependents))).all() == [None]


async def test_a_brazilian_still_has_to_answer_about_dependents(http) -> None:
    visitor = await new_visitor()
    body = {"renda_mensal": 6000, "tipo_emprego": "CLT", "despesas": 2000, "tem_dividas": False}
    refused = await http.post("/credit/simulate", json={"profile": body}, headers=visitor.headers)
    assert refused.status_code == 422
    assert InterviewRequest(**body).num_dependentes is None


async def test_a_work_code_of_the_other_country_is_not_an_error_of_ours() -> None:
    service = DecisionService()
    american, brazilian = await open_account(DENISE), await make_client()
    for cpf, profile in (
        (american.cpf, answers(emprego="CLT", dependentes=None)),
        (brazilian.cpf, answers(emprego="FULL_TIME")),
    ):
        with pytest.raises(InvalidProfile):
            await service.preview_interview(cpf, profile)


def test_the_social_security_error_says_nothing_about_the_number() -> None:
    error = SsnNotAccepted()
    assert (error.code, error.status_code) == ("ssn_not_accepted", 422)
    assert "válido" not in error.message
