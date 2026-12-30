"""A política de crédito: a fórmula do desafio e as proteções por cima dela.

Tudo aqui é função pura, então nada de banco: as propriedades rodam com centenas de clientes
sorteados em vez de quatro exemplos escolhidos a dedo.
"""

from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from src.policy.credit_policy import (
    CREDIT_POLICY,
    FLAG_EXPENSES_IMPLAUSIBLE,
    FLAG_INCOME_IMPLAUSIBLE,
    FLAG_INCOME_JUMP,
    POLICY_VERSION,
    Declaration,
    FinancialProfile,
    best_approvable_amount,
    evaluate_decrease,
    evaluate_increase,
)

scores = st.integers(0, 1000)
# Metade dos sorteios fica na faixa em que a tabela decide (até R$ 60.000): com valores soltos
# até um milhão, quase todo pedido passaria do topo e a política mal seria exercitada.
money = st.one_of(st.integers(1, 6_000_000), st.integers(1, 100_000_000)).map(
    lambda cents: Decimal(cents) / 100
)
money_or_zero = st.just(Decimal(0)) | money
profiles = st.builds(
    FinancialProfile,
    renda_mensal=money_or_zero,
    tipo_emprego=st.sampled_from(sorted(CREDIT_POLICY.employment_points)),
    despesas=money_or_zero,
    num_dependentes=st.integers(0, 20),
    tem_dividas=st.booleans(),
)


def profile(
    renda: str = "8000",
    emprego: str = "CLT",
    despesas: str = "3000",
    dependentes: int = 0,
    dividas: bool = False,
) -> FinancialProfile:
    return FinancialProfile(Decimal(renda), emprego, Decimal(despesas), dependentes, dividas)


def original_interview_score(p: FinancialProfile) -> float:
    """A fórmula do desafio, como estava em `score_service.py`, em ponto flutuante."""
    employment = {"CLT": 300, "FORMAL": 300, "PUBLICO": 300, "AUTONOMO": 200, "MEI": 200}
    return (
        min(float(p.renda_mensal) / (float(p.despesas) + 1) * 30, 400.0)
        + employment.get(p.tipo_emprego, 0)
        + {0: 100, 1: 80, 2: 60}.get(p.num_dependentes, 30)
        + (-100 if p.tem_dividas else 100)
    )


# ------------------------------------------------------------- base do desafio


@pytest.mark.parametrize(
    ("score", "current", "requested", "outcome", "rule"),
    [
        # Maria: teto de R$ 1.000 e score baixo demais para análise.
        (315, "500", "1000", "approved", "R1-WITHIN-CEILING"),
        (315, "500", "1000.01", "denied", "R4-ABOVE-CEILING"),
        (315, "500", "20000", "denied", "R4-ABOVE-CEILING"),
        # Fernanda: teto de R$ 15.000, análise até R$ 22.500.
        (720, "8000", "15000", "approved", "R1-WITHIN-CEILING"),
        (720, "8000", "15000.01", "pending_review", "R2-REVIEW-BAND"),
        (720, "8000", "22500", "pending_review", "R2-REVIEW-BAND"),
        (720, "8000", "22500.01", "denied", "R4-ABOVE-CEILING"),
        # O corte da análise é o score 600.
        (599, "3000", "7000", "denied", "R4-ABOVE-CEILING"),
        (600, "3000", "12000", "pending_review", "R2-REVIEW-BAND"),
        # Pedir o que já se tem não é aprovação, nem com o limite acima do teto.
        (870, "15000", "0.01", "already_covered", "R0-ALREADY-COVERED"),
        (43, "50000", "50000", "already_covered", "R0-ALREADY-COVERED"),
    ],
)
def test_challenge_table(score, current, requested, outcome, rule) -> None:
    evaluation = evaluate_increase(score, Decimal(current), Decimal(requested))
    assert (evaluation.outcome, evaluation.rule_id) == (outcome, rule)
    assert evaluation.reason_codes


@given(scores, money_or_zero, money)
def test_reason_of_a_denial_is_a_rule_that_applies_to_this_customer(score, current, requested):
    """A Maria, com 315, lia que até R$ 1.500 o pedido dela "iria direto para análise humana"."""
    evaluation = evaluate_increase(score, current, requested)
    if evaluation.outcome != "denied":
        return
    review_limit = evaluation.ceiling * CREDIT_POLICY.review_multiplier
    if "ABOVE_REVIEW_BAND" in evaluation.reason_codes:
        at_the_edge = evaluate_increase(score, Decimal(0), review_limit)
        assert at_the_edge.outcome == "pending_review" and requested > review_limit
    else:
        assert evaluation.reason_codes == ("ABOVE_CEILING", "SCORE_BELOW_REVIEW_MINIMUM")
        assert score < CREDIT_POLICY.review_min_score


@given(profiles.filter(lambda p: p.tipo_emprego != "APOSENTADO"))
def test_interview_formula_is_the_original_one(p: FinancialProfile) -> None:
    """A base não mudou. A folga é de um ponto, onde o `int()` cortava ruído do float."""
    total = CREDIT_POLICY.interview_points(p).total
    expected = max(0, min(1000, int(original_interview_score(p))))
    assert abs(total - expected) <= 1


@given(scores, st.integers(0, 900))
def test_blend_is_the_original_60_40(base: int, interview: int) -> None:
    assert CREDIT_POLICY.blend(base, interview) == round(0.6 * base + 0.4 * interview)


@given(scores, scores)
def test_higher_score_never_lowers_the_ceiling(a: int, b: int) -> None:
    low, high = sorted((a, b))
    assert CREDIT_POLICY.ceiling_for(low) <= CREDIT_POLICY.ceiling_for(high)


def test_bands_cover_every_score_exactly_once() -> None:
    covered = [s for b in CREDIT_POLICY.bands for s in range(b.score_min, b.score_max + 1)]
    assert covered == list(range(0, 1001))


def test_policy_cannot_be_changed_in_place() -> None:
    assert CREDIT_POLICY.version == POLICY_VERSION
    with pytest.raises(AttributeError):
        CREDIT_POLICY.review_min_score = 0  # type: ignore[misc]
    with pytest.raises(TypeError):
        CREDIT_POLICY.employment_points["CLT"] = 900  # type: ignore[index]


# ------------------------------------------------------------------ proteções


@given(scores, profiles)
def test_repeating_the_same_interview_changes_nothing(base: int, p: FinancialProfile) -> None:
    """Maria subia 315, 549, 689, 773... repetindo a mesma frase."""
    once = CREDIT_POLICY.score_after(base, p)
    assert CREDIT_POLICY.score_after(base, p) == once
    assert once <= CREDIT_POLICY.best_interview_score(base)


@pytest.mark.parametrize(
    ("p", "flags"),
    [
        (profile("8000", despesas="3000"), ()),
        # Os perfis que os críticos usaram para fabricar score.
        (profile("8000", despesas="100"), (FLAG_EXPENSES_IMPLAUSIBLE,)),
        (profile("14", despesas="0"), (FLAG_INCOME_IMPLAUSIBLE, FLAG_EXPENSES_IMPLAUSIBLE)),
        (profile("900000", despesas="1"), (FLAG_INCOME_IMPLAUSIBLE, FLAG_EXPENSES_IMPLAUSIBLE)),
        (profile("100000", despesas="1000"), (FLAG_INCOME_IMPLAUSIBLE, FLAG_EXPENSES_IMPLAUSIBLE)),
        # Limites exatos: o valor da fronteira ainda é plausível.
        (profile("50000", despesas="20000"), ()),
        (profile("50000.01", despesas="20000"), (FLAG_INCOME_IMPLAUSIBLE,)),
        (profile("100", despesas="5"), ()),
        (profile("99.99", despesas="50"), (FLAG_INCOME_IMPLAUSIBLE,)),
        # Quem não tem renda não está mentindo sobre ela.
        (profile("0", "DESEMPREGADO", "0"), ()),
    ],
)
def test_implausible_declarations_are_flagged(p, flags) -> None:
    assert CREDIT_POLICY.declaration_flags(p) == flags


@pytest.mark.parametrize(
    ("previous", "income", "jumped"),
    [("5000", "7500", False), ("5000", "7500.01", True), ("5000", "1000", False)],
)
def test_income_jump_is_above_fifty_percent(previous, income, jumped) -> None:
    flags = CREDIT_POLICY.declaration_flags(profile(income), Decimal(previous))
    assert (FLAG_INCOME_JUMP in flags) is jumped


def test_flagged_declaration_sends_only_the_dependent_increase_to_review() -> None:
    """Base 500 (teto 5.000) e entrevista até 660 (teto 8.000), com despesa implausível."""
    declaration = Declaration(profile("8000", despesas="100"), (FLAG_EXPENSES_IMPLAUSIBLE,))
    common = {"base_score": 500, "declaration": declaration}

    depends = evaluate_increase(660, Decimal(2000), Decimal(8000), **common)
    assert (depends.outcome, depends.rule_id) == ("pending_review", "R3-DECLARED-DATA-REVIEW")
    assert depends.reason_codes == (FLAG_EXPENSES_IMPLAUSIBLE,)

    # O histórico já sustentava 5.000 antes da entrevista: responder não pode piorar isso.
    already = evaluate_increase(660, Decimal(2000), Decimal(5000), **common)
    assert already.outcome == "approved"


def test_alerts_follow_a_request_that_goes_to_review_anyway() -> None:
    """Quem analisa um valor acima do teto também precisa saber que a renda saltou."""
    declaration = Declaration(profile("9000", despesas="4000"), (FLAG_INCOME_JUMP,))
    evaluation = evaluate_increase(
        720, Decimal(8000), Decimal(20000), base_score=720, declaration=declaration
    )
    assert evaluation.reason_codes == ("ABOVE_CEILING", "WITHIN_REVIEW_BAND", FLAG_INCOME_JUMP)


def test_absolute_income_caps_what_the_interview_alone_can_unlock() -> None:
    declaration = Declaration(profile("1500", despesas="151"))
    common = {"base_score": 500, "declaration": declaration}
    assert evaluate_increase(618, Decimal(2000), Decimal(7500), **common).outcome == "approved"
    above = evaluate_increase(618, Decimal(2000), Decimal("7500.01"), **common)
    assert above.outcome == "pending_review"
    assert above.reason_codes == ("LIMIT_ABOVE_INCOME_MULTIPLE",)


def test_retirement_weighs_the_same_as_the_most_stable_job() -> None:
    retired = CREDIT_POLICY.interview_points(profile("3000", "APOSENTADO", "1000"))
    civil_servant = CREDIT_POLICY.interview_points(profile("3000", "PUBLICO", "1000"))
    assert retired == civil_servant


def test_interview_is_only_worth_offering_when_it_can_help() -> None:
    can_raise = CREDIT_POLICY.interview_can_raise
    # Patricia: a melhor entrevista possível leva 920 para 912.
    assert not can_raise(score=920, base_score=920, current_limit=Decimal(50000))
    assert CREDIT_POLICY.best_interview_score(920) == 912
    assert can_raise(score=315, base_score=315, current_limit=Decimal(500))
    # A melhor entrevista leva 610 a 726 (teto de 15.000), e ele já tem 20.000.
    assert not can_raise(score=610, base_score=610, current_limit=Decimal(20000))
    # Já usou a melhor entrevista: repetir não abre faixa nenhuma.
    assert not can_raise(score=549, base_score=315, current_limit=Decimal(500))


# ------------------------------------------------------------------ inversas


@given(scores, scores)
def test_needed_points_is_the_exact_inverse_of_the_blend(base: int, target: int) -> None:
    needed = CREDIT_POLICY.interview_points_needed(base, target)

    def raw(points: int) -> int:
        return (6 * base + 4 * points + 5) // 10

    assert raw(needed) >= target
    assert needed == 0 or raw(needed - 1) < target


@given(scores, scores, money_or_zero, st.none() | profiles)
def test_best_offer_is_approved_and_nothing_above_it_is(score, base, current, p) -> None:
    declaration = p and Declaration(p, CREDIT_POLICY.declaration_flags(p))
    common = {"base_score": base, "declaration": declaration}
    offer = best_approvable_amount(score, current, **common)
    if offer is None:
        ceiling = CREDIT_POLICY.ceiling_for(score)
        assert evaluate_increase(score, current, ceiling, **common).outcome != "approved"
        just_above = current + Decimal("0.01")
        assert evaluate_increase(score, current, just_above, **common).outcome != "approved"
        return
    assert offer > current
    assert evaluate_increase(score, current, offer, **common).outcome == "approved"
    more = evaluate_increase(score, current, offer + Decimal("0.01"), **common)
    assert more.outcome != "approved"


@given(scores, money_or_zero, money)
def test_decrease_never_raises_the_limit(score, current, requested) -> None:
    evaluation = evaluate_decrease(score, current, requested)
    assert (evaluation.outcome == "approved") is (requested < current)
