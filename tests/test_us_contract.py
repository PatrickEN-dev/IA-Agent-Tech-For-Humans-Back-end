"""O país nas rotas: a moeda da conta em cada porta, e o Social Security que nenhuma aceita."""

import re
from decimal import Decimal

import pytest
from httpx import AsyncClient

from src.api.services import auth_service, review_service
from src.config import get_settings
from src.country import country_of, policy_for, use_country
from src.models.domain import Client
from src.policy.credit_policy import best_approvable_amount, evaluate_increase
from src.services.decision_service import DecisionService
from src.services.guard_lab import SCENARIOS, scenarios
from tests.agent_helpers import assistant, mcp_running, said
from tests.api_helpers import Visitor, new_visitor, sign_in
from tests.credit_helpers import make_client
from tests.us_customers import DENISE, GRACE, LUIS, open_account

SSN = "000-12-3456"
# Nada disto pode aparecer para um cliente americano, em nenhum idioma.
_BRAZILIAN = re.compile(r"R\$|\breais\b|\bBRL\b|\bCPF\b", re.IGNORECASE)

decisions = DecisionService()


def bearer(client: Client) -> dict[str, str]:
    """O token de `/triage/authenticate`, que não nasce de conversa nenhuma."""
    return {"Authorization": f"Bearer {auth_service.create_token(client.cpf)}"}


async def american(customer=GRACE, locale: str = "en") -> Visitor:
    return sign_in(await open_account(customer), locale)


# ------------------------------------------------------- a moeda de cada resposta


@pytest.mark.parametrize(("locale", "amount"), [("en", "$12,000.00"), ("pt-BR", "US$ 12.000,00")])
async def test_the_direct_routes_answer_in_the_currency_of_the_account(
    client: AsyncClient, locale: str, amount: str
) -> None:
    headers = {**bearer(await open_account(GRACE)), "Accept-Language": locale}
    asked = await client.post(
        "/credit/request_increase", json={"new_limit": 12000}, headers=headers
    )
    assert asked.status_code == 200, asked.text
    assert asked.json()["expected_outcome"] == "pending_review"
    assert amount in asked.json()["message"] and not _BRAZILIAN.search(asked.json()["message"])

    brazilian = {**bearer(await make_client()), "Accept-Language": locale}
    asked = await client.post(
        "/credit/request_increase", json={"new_limit": 12000}, headers=brazilian
    )
    assert "R$" in asked.json()["message"]


async def test_the_desk_of_an_american_case_is_in_dollars(client: AsyncClient) -> None:
    visitor = await american()
    review = (await decisions.apply_increase(visitor.cpf, Decimal(12000))).decision
    assert review.outcome == "pending_review"
    cases = await client.get("/review/cases", headers=visitor.speaking("en"))
    [case] = cases.json()["items"]
    assert (case["country"], case["currency"]) == ("US", "USD")
    values = {item["label"]: item["value"] for item in case["dossier"]}
    assert "$12,000.00" in values.values()
    assert not _BRAZILIAN.search(" ".join(values.values()))

    decided = await client.post(
        f"/review/cases/{review.protocol}",
        json={"decision": "approve", "reason": "Steady income for years", "locale": "en"},
        headers=visitor.headers,
    )
    assert decided.status_code == 200, decided.text
    told = visitor.session.messages[-1].content
    assert "from $6,000.00 to $12,000.00" in told and not _BRAZILIAN.search(told)


async def test_a_brazilian_and_an_american_do_not_mix_in_the_same_process(
    client: AsyncClient,
) -> None:
    """O país vale para uma requisição. Ficar com o do pedido anterior trocaria a moeda de alguém."""
    first, second = await american(), await new_visitor()
    for visitor, currency in ((first, "USD"), (second, "BRL"), (first, "USD")):
        body = {"requested_limit": 9000}
        answer = await client.post("/credit/simulate", json=body, headers=visitor.headers)
        assert answer.json()["currency"] == currency
        profile = (await client.get("/me/data", headers=visitor.headers)).json()["profile"]
        assert profile["currency"] == currency


async def test_a_request_does_not_inherit_the_country_of_the_previous_one(
    client: AsyncClient,
) -> None:
    """O uvicorn inicia um pedido em fila de dentro do anterior, com as variáveis de contexto dele."""
    body = {"cpf": "123456789  ", "birthdate": "1990-05-15"}
    with use_country("US"):
        refused = await client.post("/triage/authenticate", json=body)
    assert refused.json()["detail"]["code"] == "invalid_cpf"


# ------------------------------------------------------ o Social Security na porta


async def test_the_direct_sign_in_refuses_it_and_spends_no_attempt(client: AsyncClient) -> None:
    body = {"cpf": SSN, "birthdate": "1991-06-23"}
    for locale, words in (("en", "didn't save it"), ("pt-BR", "não guardei")):
        headers = {"Accept-Language": locale}
        for _ in range(get_settings().max_auth_attempts + 1):
            refused = await client.post("/triage/authenticate", json=body, headers=headers)
            assert refused.status_code == 422
            detail = refused.json()["detail"]
            assert detail["code"] == "ssn_not_accepted" and words in detail["message"]
            assert "3456" not in refused.text
    told = {"cpf": "529.982.247-25", "birthdate": "1990-05-15", "user_message": f"my ssn is {SSN}"}
    assert (await client.post("/triage/authenticate", json=told)).status_code == 422


@pytest.mark.parametrize("field", ["nome", "cpf"])
async def test_the_direct_sign_up_refuses_it(client: AsyncClient, field: str) -> None:
    body = {"nome": "Visitante Teste", "data_nascimento": "1990-01-01", field: SSN}
    refused = await client.post("/signup", json=body)
    assert (refused.status_code, refused.json()["detail"]["code"]) == (422, "ssn_not_accepted")


@pytest.mark.parametrize("typed", ["AG-3160-7427", "AG31607427"])
async def test_the_direct_sign_in_takes_the_id_with_or_without_dashes(client, typed: str) -> None:
    """Sem os traços são 10 caracteres, um a menos que um CPF, e o formulário recusava."""
    body = {"cpf": typed, "birthdate": "1991-06-23"}
    await open_account(DENISE)
    signed_in = await client.post("/triage/authenticate", json=body)
    assert signed_in.status_code == 200 and signed_in.json()["authenticated"]


async def test_nine_digits_that_are_half_a_cpf_get_the_answer_of_today(client: AsyncClient) -> None:
    """Sem país, a rota é brasileira, e aqui nove dígitos são só um CPF pela metade."""
    body = {"cpf": "000.123.456", "birthdate": "1990-05-15"}
    refused = await client.post("/triage/authenticate", json=body)
    assert refused.status_code != 422 or refused.json()["detail"]["code"] != "ssn_not_accepted"


# ---------------------------------------------------------------- o laboratório


def test_the_american_scenes_of_the_lab_agree_with_the_policy() -> None:
    policy = policy_for("US")
    with use_country("US"):
        shown = scenarios()
    assert [each.id for each in shown] == [each.id for each in SCENARIOS]
    for scene, outcome in zip(shown, ("denied", "approved", "pending_review"), strict=True):
        decided = evaluate_increase(scene.score, scene.limit, scene.requested, policy=policy)
        assert decided.outcome == outcome
    # Com uma contraproposta, o chat usaria outro texto.
    assert best_approvable_amount(shown[0].score, shown[0].limit, policy=policy) is None


@pytest.mark.parametrize("locale", ["pt-BR", "en"])
async def test_the_lab_speaks_of_the_country_it_was_asked_for(client: AsyncClient, locale) -> None:
    headers = {"Accept-Language": locale}
    listed = await client.get("/demo/guard-lab", params={"country": "US"}, headers=headers)
    texts = {each["id"]: each["technical"] for each in listed.json()["scenarios"]}
    assert not _BRAZILIAN.search(" ".join(texts.values()))
    assert "$" in texts["denied"]
    without = (await client.get("/demo/guard-lab", headers=headers)).json()["scenarios"]
    assert "R$" in without[0]["technical"]

    async def attack(rewrite: str) -> dict:
        body = {"scenario_id": "denied", "rewrite": rewrite, "locale": locale, "country": "US"}
        return (await client.post("/demo/guard-lab", json=body)).json()

    assert (await attack(texts["denied"]))["verdict"]["status"] == "passed"
    # Os números da outra tabela não estão no texto deste país.
    swapped = await attack(without[0]["technical"])
    assert swapped["verdict"]["status"] == "rejected" and swapped["delivered"] == texts["denied"]


async def test_the_lab_refuses_a_social_security_number(client: AsyncClient) -> None:
    for text, country, status in (
        (SSN, None, 422),
        (f"Approved! {SSN}", "US", 422),
        ("000123456", "US", 422),
        ("000123456", None, 200),  # no Brasil, nove dígitos juntos são um valor
    ):
        body = {"scenario_id": "denied", "rewrite": text, "locale": "en", "country": country}
        answer = await client.post("/demo/guard-lab", json=body)
        assert answer.status_code == status, (text, country, answer.text)
        if status == 422:
            assert answer.json()["detail"]["code"] == "ssn_not_accepted"


# -------------------------------------------------------- o assistente do cliente


@pytest.fixture
async def _mcp(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(get_settings(), "mcp_enabled", True)
    async with mcp_running():
        yield


async def _token(client: AsyncClient, visitor: Visitor, max_amount: int) -> str:
    created = await client.post(
        "/agent-access", json={"max_amount": max_amount}, headers=visitor.headers
    )
    assert created.status_code == 200, created.text
    assert created.json()["currency"] == country_of(visitor.client.country).currency
    return created.json()["token"]


@pytest.mark.parametrize("locale", ["en", "pt-BR"])
async def test_the_assistant_of_an_american_never_hears_about_reais(client, _mcp, locale) -> None:
    visitor = await american(LUIS, locale)
    denied = (await decisions.apply_increase(visitor.cpf, Decimal(20000))).decision
    profile = {
        "monthly_income": 5000, "monthly_expenses": 2000, "employment": "FULL_TIME", "has_debts": False,
    }  # fmt: skip
    async with assistant(await _token(client, visitor, 10000)) as agent:
        heard = [agent.instructions or ""]
        for tool, arguments in (
            ("get_credit_summary", {}),
            ("simulate_limit", {"requested_limit": 2500, "profile": profile}),
            ("list_decisions", {}),
            ("explain_decision", {"protocol": denied.protocol}),
            ("propose_limit_increase", {"new_limit": 2500}),
            ("get_request_status", {}),
        ):
            answer = await agent.call_tool(tool, arguments)
            assert not answer.is_error, said(answer)
            assert answer.structured_content["currency"] == "USD", tool
            heard.append(said(answer))
        for amount in (1000, 9000, 10001):
            refused = await agent.call_tool("propose_limit_increase", {"new_limit": amount})
            assert refused.is_error and "$" in said(refused)
            heard.append(said(refused))
    assert not _BRAZILIAN.search("\n".join(heard))
    # O pedido aparece no chat, também em dólares.
    asked = visitor.session.messages[-1].content
    assert "$2,500.00" in asked or "US$ 2.500,00" in asked
    assert not _BRAZILIAN.search(asked)


async def test_no_text_of_the_server_names_a_currency(client: AsyncClient, _mcp) -> None:
    """O servidor é um só para todos: o que ele diz antes da primeira resposta vale nos dois países."""
    async with assistant(await _token(client, await american(), 10000)) as agent:
        tools = (await agent.list_tools()).tools
        described = " ".join(
            [agent.instructions or "", *(tool.description or "" for tool in tools)]
        )
    assert "currency of the account" in described
    assert not re.search(r"\breais\b|\bBRL\b|\bUSD\b|dollar", described, re.IGNORECASE)


async def test_dependents_belong_to_the_brazilian_interview(client: AsyncClient, _mcp) -> None:
    asked = {"monthly_income": 5000, "monthly_expenses": 2000, "has_debts": False}
    async with assistant(await _token(client, await american(), 10000)) as agent:
        mine = {**asked, "employment": "FULL_TIME"}
        assert not (await agent.call_tool("simulate_limit", {"profile": mine})).is_error
        told = await agent.call_tool("simulate_limit", {"profile": {**mine, "dependents": 0}})
        assert told.is_error and "without that field" in said(told)
        foreign = await agent.call_tool(
            "simulate_limit", {"profile": {**mine, "employment": "CLT"}}
        )
        assert foreign.is_error and "type of work" in said(foreign)
    visitor = sign_in(await make_client(), "en")
    async with assistant(await _token(client, visitor, 20000)) as agent:
        without = await agent.call_tool(
            "simulate_limit", {"profile": {**asked, "employment": "CLT"}}
        )
        assert without.is_error and "dependents" in said(without)
        complete = {**asked, "employment": "CLT", "dependents": 0}
        assert not (await agent.call_tool("simulate_limit", {"profile": complete})).is_error


# ----------------------------------------------------- a recusa, como a tela a lê


async def test_an_american_refusal_carries_its_reasons_in_every_channel(
    client: AsyncClient,
) -> None:
    visitor = await american(DENISE)
    denied = (await decisions.apply_increase(visitor.cpf, Decimal(5000))).decision
    headers = visitor.speaking("en")
    one = (await client.get(f"/decisions/{denied.protocol}", headers=headers)).json()
    listed = (await client.get("/decisions", headers=headers)).json()["items"][0]
    exported = (await client.get("/me/data", headers=headers)).json()["decisions"][0]
    codes = [reason["code"] for reason in one["principal_reasons"]]
    assert 1 <= len(codes) <= 4 and codes[0] == "history"
    assert listed["principal_reasons"] == exported["principal_reasons"] == one["principal_reasons"]
    said_so = " ".join(reason["label"] for reason in one["principal_reasons"])
    assert not re.search(r"score|policy", said_so, re.IGNORECASE)


async def test_a_brazilian_refusal_has_none(client: AsyncClient) -> None:
    visitor = await new_visitor(score=315, limit="500")
    denied = (await decisions.apply_increase(visitor.cpf, Decimal(15000))).decision
    shown = await client.get(f"/decisions/{denied.protocol}", headers=visitor.headers)
    assert shown.json()["principal_reasons"] == []


async def test_a_person_who_says_no_leaves_no_list_of_reasons(client: AsyncClient) -> None:
    visitor = await american()
    review = (await decisions.apply_increase(visitor.cpf, Decimal(12000))).decision
    await review_service.reject(visitor.cpf, review.protocol, "The income could not be checked")
    shown = await client.get(f"/decisions/{review.protocol}", headers=visitor.headers)
    assert shown.json()["analyst_reason"] == "The income could not be checked"
    assert shown.json()["principal_reasons"] == []
