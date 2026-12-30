"""Avisos: no máximo um, tirado de dado real, e nunca mais crédito para quem já deve."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from src.i18n import use_locale
from src.models.domain import Client
from src.policy.credit_policy import CREDIT_POLICY, Declaration, best_approvable_amount
from src.services.decision_service import CreditStanding, DecisionService
from src.services.insights import InsightService, pick_insight
from src.services.review_service import ReviewService
from tests.credit_helpers import answers, make_client, travel_to
from tests.test_credit_policy import money_or_zero, profiles, scores

NOW = datetime(2026, 12, 30, 15, tzinfo=UTC)
decisions = DecisionService()
reviews = ReviewService()
insights = InsightService()


def standing(score: int, limit: Decimal, profile=None, base: int | None = None) -> CreditStanding:
    base = score if base is None else base
    declaration = profile and Declaration(profile, CREDIT_POLICY.declaration_flags(profile), NOW)
    return CreditStanding(
        client=Client("1" * 11, "Teste Silva", "1990-01-01", score, limit, base_score=base),
        ceiling=CREDIT_POLICY.ceiling_for(score),
        standing=CREDIT_POLICY.standing(score, limit),
        best_offer=best_approvable_amount(
            score, limit, base_score=base, declaration=declaration
        ),
        interview_can_help=CREDIT_POLICY.interview_can_raise(
            score=score, base_score=base, current_limit=limit
        ),
        next_interview_at=None,
        declaration=declaration,
        latest_profile=profile,
        open_review=None,
    )


@pytest.mark.parametrize(
    ("facts", "code", "action"),
    [
        (standing(720, Decimal(8000)), "ROOM_TO_GROW", "request_increase"),
        (standing(315, Decimal(1000)), "INTERVIEW_MAY_HELP", "interview"),
        (standing(43, Decimal(50000)), "LIMIT_ABOVE_CEILING", "score_info"),
        # Patricia: topo da tabela, nada de útil a dizer.
        (standing(920, Decimal(50000)), None, None),
        (standing(720, Decimal(8000), answers(dividas=True)), "CLEAR_DEBTS_FIRST", None),
    ],
)
def test_one_insight_per_situation(facts, code, action) -> None:
    insight = pick_insight(facts, [], NOW)
    assert (insight and insight.code, insight and insight.action) == (code, action)


@given(scores, scores, money_or_zero, profiles)
def test_debt_is_never_answered_with_more_credit(score, base, limit, profile) -> None:
    insight = pick_insight(standing(score, limit, profile, base), [], NOW)
    if profile.tem_dividas and insight is not None:
        assert insight.action not in ("request_increase", "interview")


@given(scores, money_or_zero, st.none() | profiles, st.sampled_from(["pt-BR", "en"]))
def test_message_is_complete_in_both_languages(score, limit, profile, locale) -> None:
    with use_locale(locale):
        insight = pick_insight(standing(score, limit, profile), [], NOW)
    assert insight is None or (insight.message and "{" not in insight.message)


async def test_review_is_followed_from_open_to_answered(monkeypatch) -> None:
    travel_to(monkeypatch, NOW)
    client = await make_client()
    waiting = (await decisions.apply_increase(client.cpf, Decimal(20000))).decision
    first = await insights.for_customer(client.cpf)
    assert (first.code, first.action) == ("REVIEW_OPEN", "request_status")
    assert waiting.protocol in first.message

    travel_to(monkeypatch, NOW + timedelta(hours=1))
    await reviews.approve(client.cpf, waiting.protocol, "Tudo certo")
    answered = await insights.for_customer(client.cpf)
    assert (answered.code, answered.action) == ("REVIEW_APPROVED", "explain_decision")

    # Notícia velha deixa de ser notícia.
    travel_to(monkeypatch, NOW + timedelta(days=8))
    later = await insights.for_customer(client.cpf)
    assert later.code == "LIMIT_ABOVE_CEILING"


async def test_late_answer_is_news_even_after_a_newer_request(monkeypatch) -> None:
    """O pedido é antigo e a resposta é de agora: vale a hora da resposta."""
    travel_to(monkeypatch, NOW)
    client = await make_client()
    waiting = (await decisions.apply_increase(client.cpf, Decimal(20000))).decision
    travel_to(monkeypatch, NOW + timedelta(hours=1))
    await decisions.apply_increase(client.cpf, Decimal(9000))
    travel_to(monkeypatch, NOW + timedelta(hours=2))
    await reviews.reject(client.cpf, waiting.protocol, "Renda não comprovada")
    assert (await insights.for_customer(client.cpf)).code == "REVIEW_REJECTED"


async def test_debt_declared_during_the_cooldown_still_counts_here() -> None:
    """A segunda entrevista não muda o score, mas ele ouviu "dá para pedir mais" mesmo assim."""
    client = await make_client(score=700, limit="2000")
    await decisions.apply_interview(client.cpf, answers())
    assert (await insights.for_customer(client.cpf)).code == "ROOM_TO_GROW"
    await decisions.apply_interview(client.cpf, answers(dividas=True))
    # Nem convite, nem a promessa de 80 pontos: esta dívida não pesou no score de hoje.
    assert await insights.for_customer(client.cpf) is None


async def test_spending_more_than_earning_is_not_answered_with_credit() -> None:
    client = await make_client(score=700, limit="2000")
    await decisions.apply_interview(client.cpf, answers("3000", despesas="3000.01"))
    assert await insights.for_customer(client.cpf) is None


async def test_promised_points_for_clearing_debts_are_exact() -> None:
    client = await make_client(score=700, limit="2000")
    owing = answers(dividas=True)
    await decisions.apply_interview(client.cpf, owing)
    with use_locale("en"):
        insight = await insights.for_customer(client.cpf)
    gain = CREDIT_POLICY.score_after(700, answers()) - CREDIT_POLICY.score_after(700, owing)
    assert insight.code == "CLEAR_DEBTS_FIRST" and f"{gain} points" in insight.message
