"""Histórias sorteadas de um cliente: o que precisa valer em qualquer ordem de acontecimentos.

Os outros testes escolhem o caso. Aqui o Hypothesis mistura aumento, redução, entrevista,
contestação, análise e dias passando, e depois de cada passo confere as mesmas garantias. É onde
aparecem as combinações que ninguém pensou em escrever.
"""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from hypothesis import HealthCheck, event, given, settings
from hypothesis import strategies as st

from src.i18n import use_locale
from src.models.credit_schemas import DecisionView, ReviewCaseView
from src.models.domain import Client
from src.policy.credit_policy import CREDIT_POLICY, FinancialProfile
from src.services.decision_service import DecisionService
from src.services.insights import InsightService
from src.services.review_service import ReviewService
from src.utils import clock
from src.utils.exceptions import ReviewAboveAuthority, ReviewAlreadyOpen, ReviewNotAllowed
from tests.credit_helpers import make_client, reload

decisions = DecisionService()
reviews = ReviewService()
insights = InsightService()

CENT = Decimal("0.01")
# Valores em volta do teto de quem pede, e um centavo depois de cada fronteira: é ali que a
# decisão muda. Com valores soltos, quase nenhuma história chegava à análise humana.
amounts = st.tuples(
    st.sampled_from(["0.1", "0.5", "1", "1.2", "1.5", "3"]).map(Decimal),
    st.sampled_from([Decimal(0), CENT]),
)
answered = st.builds(
    FinancialProfile,
    renda_mensal=st.sampled_from(["0", "50", "900", "2000", "8000", "14000", "60000"]).map(Decimal),
    tipo_emprego=st.sampled_from(sorted(CREDIT_POLICY.employment_points)),
    despesas=st.sampled_from(["0", "40", "450", "1800", "4000", "20000"]).map(Decimal),
    num_dependentes=st.integers(0, 4),
    tem_dividas=st.booleans(),
)
steps = st.one_of(
    st.tuples(st.just("increase"), amounts),
    st.tuples(st.just("decrease"), amounts),
    st.tuples(st.just("interview"), answered),
    st.tuples(st.just("wait"), st.integers(1, 40)),
    st.tuples(st.sampled_from(["contest", "withdraw", "approve", "reject"]), st.none()),
)


def _amount(client: Client, value: tuple[Decimal, Decimal]) -> Decimal:
    share, extra = value
    return CREDIT_POLICY.ceiling_for(client.score) * share + extra


async def _increase(before: Client, requested: Decimal) -> None:
    simulated = await decisions.simulate(before.cpf, requested)
    offer = (await decisions.standing(before.cpf)).best_offer
    result = await decisions.apply_increase(before.cpf, requested)
    after = await reload(before)

    # O que foi simulado é o que acontece, e pedir aumento nunca custa limite.
    outcome = result.decision.outcome if result.status == "created" else "pending_review"
    event(f"aumento: {outcome}")
    assert simulated.outcome == outcome
    if outcome == "approved":
        assert after.limite_atual == requested <= CREDIT_POLICY.ceiling_for(after.score)
        assert offer is not None and requested <= offer
    else:
        assert after.limite_atual == before.limite_atual


async def _interview(before: Client, profile: FinancialProfile) -> None:
    result = await decisions.apply_interview(before.cpf, profile)
    event(f"entrevista: {result.decision.outcome}")
    after = await reload(before)
    assert (after.limite_atual, after.base_score) == (before.limite_atual, before.base_score)
    best = CREDIT_POLICY.best_interview_score(before.base_score)
    assert after.score <= max(best, before.score)


async def _review(before: Client, action: str) -> None:
    history = await decisions.list_decisions(before.cpf)
    target = next((item for item in history if item.is_open_review), None)
    contested = next((item for item in history if item.can_request_review), None)
    if target is None and contested is None:
        return
    try:
        # Sem nada na fila, contesta primeiro: senão quase nenhuma história chega ao analista.
        if action == "contest" or target is None:
            target = contested or target
            await reviews.request_review(before.cpf, target.protocol, "Discordo da decisão")
        if action == "withdraw":
            await reviews.withdraw(before.cpf, target.protocol)
        elif action != "contest":
            await getattr(reviews, action)(before.cpf, target.protocol, "Documentos conferidos")
    except (ReviewAboveAuthority, ReviewAlreadyOpen, ReviewNotAllowed) as error:
        action = error.code
    event(f"análise: {action}")

    after = await reload(before)
    if action == "approve":
        authority = CREDIT_POLICY.analyst_authority(after.score)
        assert after.limite_atual == target.requested <= authority
    else:
        assert after.limite_atual == before.limite_atual


async def _always_true(client: Client) -> None:
    standing = await decisions.standing(client.cpf)
    history = await decisions.list_decisions(client.cpf)
    assert sum(item.is_open_review for item in history) <= 1
    if standing.open_review is not None:
        assert standing.open_review.requested > standing.client.limite_atual

    for locale in ("pt-BR", "en"):
        with use_locale(locale):
            views = [DecisionView.of(item) for item in history[:2]]
            cases = await reviews.list_cases(client.cpf, include_decided=True)
            views += [ReviewCaseView.of_case(case) for case in cases]
            insight = await insights.for_customer(client.cpf)
        texts = [part.text for view in views for part in (*view.reasons, *view.counterfactuals)]
        # Um texto sem tradução volta como a própria chave.
        assert all(text and "{" not in text and "policy." not in text for text in texts)

    if insight is not None and insight.action in ("request_increase", "interview"):
        latest = standing.latest_profile
        assert latest is None or not latest.tem_dividas


@settings(
    max_examples=40,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
@given(
    base=st.sampled_from([43, 315, 550, 599, 600, 720, 920]),
    tenths=st.integers(1, 12),
    story=st.lists(steps, min_size=5, max_size=12),
)
async def test_any_story_keeps_the_promises(monkeypatch, base, tenths, story) -> None:
    now = datetime(2026, 12, 30, 15, tzinfo=UTC)
    with monkeypatch.context() as patch:
        patch.setattr(clock, "now_utc", lambda: now)
        # Até 1,2 vez o teto: o limite concedido com um score que já foi maior também existe.
        client = await make_client(base, str(CREDIT_POLICY.ceiling_for(base) * tenths / 10))
        for step, value in story:
            now += timedelta(days=value) if step == "wait" else timedelta(seconds=1)
            before = await reload(client)
            if step == "increase":
                await _increase(before, _amount(before, value))
            elif step == "interview":
                await _interview(before, value)
            elif step == "decrease":
                target = _amount(before, value)
                await decisions.apply_decrease(client.cpf, target)
                assert (await reload(client)).limite_atual == min(target, before.limite_atual)
            elif step != "wait":
                await _review(before, step)
            await _always_true(client)
