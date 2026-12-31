"""A decisão em uma conta americana: os números de cada cliente da demonstração e como se diz não.

Lá uma recusa precisa trazer os motivos principais, e "não atingiu o score" não é um deles. Os números
são os da tabela do plano, escritos à mão: se a política mudar, é aqui que se percebe.
"""

from datetime import UTC, datetime
from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from src.country import policy_for, use_country
from src.db.repositories import ClientRepository
from src.i18n import t, use_locale
from src.models.credit_schemas import DecisionView
from src.models.domain import Decision
from src.policy.credit_policy import Declaration, FinancialProfile, evaluate_increase
from src.policy.explanation import principal_reasons, score_factors
from src.policy.us_policy import US_CREDIT_POLICY
from src.services.decision_service import DecisionService
from src.services.review_service import ReviewService
from src.utils.exceptions import InvalidProfile, SsnNotAccepted
from tests.api_helpers import sign_in
from tests.credit_helpers import answers, make_client
from tests.us_customers import DENISE, GRACE, HELEN, LUIS, US_CUSTOMERS, UsCustomer, open_account
from tests.us_talk import talk_as_american

service = DecisionService()
reviews = ReviewService()
LIMIT = Decimal(300)
AMERICAN_WORK = sorted(US_CREDIT_POLICY.employment_points)


async def _ask_for(customer: UsCustomer, amount: int) -> Decision:
    client = await open_account(customer)
    return (await service.apply_increase(client.cpf, Decimal(amount))).decision


def _codes(decision: Decision) -> list[str]:
    return [reason.code for reason in principal_reasons(decision)]


# ------------------------------------------------------------ os quatro clientes


@pytest.mark.parametrize(
    ("customer", "score", "ceiling", "asked", "outcome", "limit_after"),
    [
        (DENISE, 316, 500, 5000, "denied", 300),
        (DENISE, 316, 500, 500, "approved", 500),
        (LUIS, 552, 3000, 2500, "approved", 2500),
        (GRACE, 722, 10000, 12000, "pending_review", 6000),
        (GRACE, 722, 10000, 15000, "pending_review", 6000),
        (GRACE, 722, 10000, 15001, "denied", 6000),
        (HELEN, 920, 25000, 25000, "already_covered", 25000),
        (HELEN, 920, 25000, 60000, "denied", 25000),
    ],
)
async def test_each_customer_shows_one_result(
    customer, score, ceiling, asked, outcome, limit_after
) -> None:
    client = await open_account(customer)
    standing = await service.standing(client.cpf)
    assert (standing.client.score, standing.ceiling) == (score, ceiling)
    decision = (await service.apply_increase(client.cpf, Decimal(asked))).decision
    assert (decision.outcome, decision.limit_after) == (outcome, limit_after)
    assert decision.policy_version == "US-2027.1"


@pytest.mark.parametrize("customer", US_CUSTOMERS, ids=lambda each: each.client.nome)
def test_the_answers_give_the_score_of_the_plan(customer: UsCustomer) -> None:
    base = customer.client.base_score
    assert base is not None
    assert US_CREDIT_POLICY.score_after(base, customer.profile) == customer.client.score


@pytest.mark.parametrize("work", ["PART_TIME", "RETIRED", "OTHER_INCOME"])
def test_where_the_income_comes_from_does_not_lower_it(work: str) -> None:
    def total(code: str) -> int:
        profile = FinancialProfile(Decimal(3000), code, Decimal(2000), None, False)
        return US_CREDIT_POLICY.interview_points(profile).total

    assert total(work) == total("FULL_TIME")


# ------------------------------------------------------------- dizer o motivo


async def test_the_reasons_are_the_points_lost_from_the_largest_down() -> None:
    decision = await _ask_for(DENISE, 5000)
    assert decision.declaration is not None
    factors = score_factors(
        decision.base_score, decision.declaration.profile, policy_for("US")
    )
    lost = {factor.code: factor.max_points - factor.points for factor in factors}
    assert {code: round(points, 1) for code, points in lost.items()} == {
        "history": Decimal("411.6"),
        "debts": 120,
        "income": Decimal("112.6"),
        "employment": 40,
    }
    assert _codes(decision) == ["history", "debts", "income", "self_employed"]
    with use_country("US"), use_locale("en"):
        assert [reason.label for reason in principal_reasons(decision)] == [
            "Length of history with this bank",
            "Debt past due or in collections",
            "Expenses are high for the income you told us",
            "Income from self-employment, which varies more",
        ]


async def test_above_the_highest_limit_comes_first() -> None:
    decision = await _ask_for(HELEN, 60000)
    assert _codes(decision) == ["above_highest_limit", "history"]
    with use_country("US"), use_locale("en"):
        assert principal_reasons(decision)[0].label == (
            "The amount is above the most this bank approves without a person, $25,000.00"
        )
    with use_country("US"), use_locale("pt-BR"):
        assert "US$ 25.000,00" in principal_reasons(decision)[0].label


async def test_without_an_interview_the_only_reason_is_the_one_that_was_scored() -> None:
    client = await ClientRepository().create(DENISE.client)
    decision = (await service.apply_increase(client.cpf, Decimal(5000))).decision
    assert decision.outcome == "denied"
    assert _codes(decision) == ["history"]


async def test_brazil_lists_no_main_reasons() -> None:
    client = await make_client(315, "500")
    decision = (await service.apply_increase(client.cpf, Decimal(20000))).decision
    assert decision.outcome == "denied"
    assert principal_reasons(decision) == ()
    assert DecisionView.of(decision).principal_reasons == []


@given(
    base=st.integers(0, 1000),
    income=st.integers(0, 40_000),
    spent=st.integers(0, 200),
    work=st.sampled_from(AMERICAN_WORK),
    past_due=st.booleans(),
    asked=st.integers(301, 100_000),
)
def test_every_refusal_of_the_system_has_one_to_four_reasons(
    base, income, spent, work, past_due, asked
) -> None:
    profile = FinancialProfile(
        Decimal(income), work, Decimal(income * spent) / 100, None, past_due
    )
    decision = _refused(base, profile, Decimal(asked))
    if decision is None:
        return
    codes = _codes(decision)
    assert 1 <= len(codes) <= 4
    assert len(set(codes)) == len(codes)
    assert not {"score", "policy", "dependents", "employment"} & set(codes)
    assert ("above_highest_limit" in codes) == (asked > 25_000)


def _refused(base: int, profile: FinancialProfile, asked: Decimal) -> Decision | None:
    """A recusa como o banco a grava, sem banco. `None` quando a política não recusa."""
    score = US_CREDIT_POLICY.score_after(base, profile)
    declaration = Declaration(profile, US_CREDIT_POLICY.declaration_flags(profile))
    evaluation = evaluate_increase(
        score, LIMIT, asked, base_score=base, declaration=declaration, policy=US_CREDIT_POLICY
    )
    if evaluation.outcome != "denied":
        return None
    return Decision(
        protocol="BA-2026-7F3K9Q",
        cpf=DENISE.client.cpf,
        kind="limit_increase",
        outcome="denied",
        requested=asked,
        limit_before=LIMIT,
        limit_after=LIMIT,
        score_before=score,
        score_after=score,
        base_score=base,
        ceiling=evaluation.ceiling,
        policy_version=US_CREDIT_POLICY.version,
        rule_id=evaluation.rule_id,
        reason_codes=evaluation.reason_codes,
        origin="web",
        created_at=datetime(2026, 12, 30, tzinfo=UTC),
        declaration=declaration,
    )


# ------------------------------------------------------------- o que se lê


@pytest.mark.parametrize(
    ("locale", "ask", "why", "title", "first", "passes"),
    [
        (
            "en",
            "I want to raise my limit to $5,000",
            "why was it denied?",
            "The main reasons:",
            "- Length of history with this bank",
            "A request for up to $500.00 would be approved right away.",
        ),
        (
            "pt-BR",
            "quero aumentar meu limite para 5 mil dólares",
            "por que foi negado?",
            "Os motivos principais:",
            "- Tempo de histórico com este banco",
            "Um pedido de até US$ 500,00 seria aprovado na hora.",
        ),
    ],
)
async def test_denise_reads_the_reasons_before_the_score(
    client, locale, ask, why, title, first, passes
) -> None:
    talk = await talk_as_american(client, DENISE, locale)
    denied = await talk.say(ask)
    assert denied["decision"]["outcome"] == "denied"
    assert [reason["code"] for reason in denied["decision"]["principal_reasons"]] == [
        "history", "debts", "income", "self_employed",
    ]  # fmt: skip
    # Os motivos estão no cartão. Repetidos no texto, a lista aparecia duas vezes seguidas.
    assert title not in denied["message"] and passes in denied["message"]
    assert "score" not in denied["message"].split(passes)[0].lower()
    said = (await talk.say(why))["message"]
    assert title in said and passes in said
    # O score pode vir depois, para explicar a conta. O primeiro motivo nunca é ele.
    assert "score" not in said[: said.index(first)].lower()


async def test_the_explanation_says_what_this_decision_is_not(client) -> None:
    talk = await talk_as_american(client, DENISE)
    said = (await talk.say("I want to raise my limit to $5,000", "why was it denied?"))["message"]
    assert "Not a legal notice. No credit report was used." in said


async def test_a_what_if_does_not_blame_the_score(client) -> None:
    talk = await talk_as_american(client, GRACE)
    said = (await talk.say("what if I asked for $40,000?"))["message"]
    assert "$40,000.00 would not be approved today." in said
    assert "score" not in said.lower()


async def test_the_score_is_never_called_fico(client) -> None:
    talk = await talk_as_american(client, GRACE)
    said = (await talk.say("what is my score?"))["message"]
    assert "the bank's own score, from 0 to 1,000. It is not a FICO score." in said
    assert "ependents" not in said


def test_in_portuguese_expenses_have_one_name() -> None:
    """A mesma resposta dizia "comparada aos gastos" em uma linha e "comparada às despesas" na outra."""
    keys = (
        "policy.principal.income", "policy.factor.income", "support.score_made_of",
        "interview.summary", "offer.explain.interview",
    )  # fmt: skip
    with use_country("US"), use_locale("pt-BR"):
        texts = [t(key).lower() for key in keys]
        assert "Não é um score FICO." in t("support.score")
    assert [text for text in texts if "despesas" not in text or "gastos" in text] == []


# ------------------------------------------------------------ quando uma pessoa decide


async def test_a_refusal_by_a_person_has_her_words_and_no_list(client) -> None:
    talk = await talk_as_american(client, GRACE)
    await talk.say("I want to raise my limit to $12,000", "yes")
    waiting = (await talk.decisions())[0]
    decided = await reviews.reject(
        waiting.cpf, waiting.protocol, "Two late payments with us since October."
    )
    assert principal_reasons(decided) == ()
    said = (await talk.say("why was it denied?"))["message"]
    assert "Two late payments with us since October." in said
    assert "main reasons" not in said
    assert "ceiling" not in said and "score" not in said


async def test_the_desk_has_no_line_about_dependents() -> None:
    decision = await _ask_for(GRACE, 12000)
    with use_country("US"), use_locale("en"):
        case = await reviews.get_case(decision.cpf, decision.protocol)
    shown = " ".join(f"{item.label} {item.value}" for item in case.dossier)
    assert "None" not in shown and "ependent" not in shown
    assert "$7,400.00" in shown and "full time" in shown.lower()
    assert "Debt past due" in shown
    assert "Type of work Full time" in shown and "out of 1,000 points" in shown


@pytest.mark.parametrize("text", ["my SSN is 000-12-3456", "000 12 3456, he owes us"])
async def test_a_social_security_number_is_not_kept_as_a_reason(text: str) -> None:
    denied = await _ask_for(DENISE, 5000)
    with pytest.raises(SsnNotAccepted):
        await reviews.request_review(denied.cpf, denied.protocol, text)
    # O pedido não ficou pela metade: sem o número, a revisão segue.
    waiting = await reviews.request_review(denied.cpf, denied.protocol, "I paid that debt")
    for decide in (reviews.approve, reviews.reject):
        with pytest.raises(SsnNotAccepted):
            await decide(waiting.cpf, waiting.protocol, text)
    assert (await service.get_decision(waiting.cpf, waiting.protocol)).is_open_review


# ------------------------------------------------------------ as respostas de cada país


@pytest.mark.parametrize("code", ["CLT", "MEI", "AUTONOMO"])
async def test_a_brazilian_work_code_is_refused_in_an_american_account(client, code) -> None:
    visitor = sign_in(await open_account(GRACE), "en")
    body = {"renda_mensal": 7400, "tipo_emprego": code, "despesas": 4100, "tem_dividas": False}
    refused = await client.post(
        "/credit/simulate", json={"profile": body}, headers=visitor.headers
    )
    assert refused.status_code == 422


@pytest.mark.parametrize("code", AMERICAN_WORK)
async def test_an_american_work_code_is_refused_in_a_brazilian_account(code: str) -> None:
    brazilian = await make_client()
    with pytest.raises(InvalidProfile):
        await service.apply_interview(brazilian.cpf, answers(emprego=code))


async def test_dependents_are_not_a_factor_of_an_american_score() -> None:
    factors = score_factors(GRACE.client.base_score or 0, GRACE.profile, US_CREDIT_POLICY)
    assert [factor.code for factor in factors] == ["history", "income", "employment", "debts"]
    assert sum(factor.max_points for factor in factors) == 1000
