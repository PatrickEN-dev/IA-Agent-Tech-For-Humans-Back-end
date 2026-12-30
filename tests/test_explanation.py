"""Explicações: o que dizemos ao cliente precisa ser verdade segundo a própria política.

Cada contrafactual marcado como alcançável é conferido aplicando a mudança e rodando a regra
de novo. Se o texto promete "seria aprovado na hora", a política tem que aprovar.
"""

import re
from datetime import UTC, datetime
from decimal import ROUND_FLOOR, Decimal

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from src.i18n import use_locale
from src.policy.credit_policy import (
    CREDIT_POLICY,
    FLAG_INCOME_JUMP,
    Declaration,
    FinancialProfile,
    evaluate_increase,
)
from src.policy.explanation import describe_score_change, score_factors, simulate
from tests.test_credit_policy import money, money_or_zero, profile, profiles, scores

LATER = datetime(2027, 1, 29, 12, tzinfo=UTC)
PATRICIA_LIMIT = Decimal(50000)


@st.composite
def refusable_cases(draw) -> tuple:
    """Clientes comuns pedindo um pouco acima do que têm: onde as contrafactuais aparecem."""
    base = draw(st.integers(250, 800))
    income = draw(st.integers(800, 20_000))
    declared = FinancialProfile(
        renda_mensal=Decimal(income),
        tipo_emprego=draw(st.sampled_from(sorted(CREDIT_POLICY.employment_points))),
        despesas=Decimal(income * draw(st.integers(20, 130))) / 100,
        num_dependentes=draw(st.integers(0, 4)),
        tem_dividas=draw(st.booleans()),
    )
    ceiling = CREDIT_POLICY.ceiling_for(CREDIT_POLICY.score_after(base, declared))
    current = ceiling * draw(st.integers(0, 10)) / 10
    requested = draw(st.sampled_from([Decimal(v) for v in (1000, 3000, 5000, 8000, 12000, 15000, 22500)]))
    return base, current, requested, declared


def by_code(items) -> dict:
    return {item.code: item for item in items}


# -------------------------------------------------------------------- simular


def test_maria_denied_twenty_thousand() -> None:
    result = simulate(315, 315, Decimal(500), Decimal(20000))
    assert result.outcome == "denied"
    assert (result.ceiling_now, result.next_band.points_missing) == (Decimal(1000), 85)
    assert (result.best_case.score, result.best_case.ceiling) == (549, Decimal(5000))

    found = by_code(result.counterfactuals)
    assert found["LOWER_AMOUNT"].params["amount"] == 1000
    # 20.000 pede score 800, e a melhor entrevista da Maria para em 549.
    assert found["SCORE_FOR_APPROVAL"].reachable is False
    assert found["SCORE_FOR_APPROVAL"].params["best_score"] == 549


def test_maria_can_reach_five_thousand_through_an_interview() -> None:
    needed = by_code(simulate(315, 315, Decimal(500), Decimal(5000)).counterfactuals)[
        "SCORE_FOR_APPROVAL"
    ]
    assert needed.reachable
    # (500 - 0,5 - 0,6 * 315) / 0,4 = 776,25
    assert needed.params["interview_points"] == 777
    assert needed.params["min_income"] == 1000


def test_patricia_is_told_the_interview_can_only_hurt() -> None:
    result = simulate(920, 920, PATRICIA_LIMIT, Decimal(100000))
    assert result.outcome == "denied"
    assert result.next_band is None
    assert result.best_case.score == 912
    assert set(by_code(result.counterfactuals)) == {"ABOVE_TOP_BAND"}


def test_cooldown_makes_the_interview_unreachable_today() -> None:
    result = simulate(
        315, 315, Decimal(500), Decimal(5000), profile(), interview_available_from=LATER
    )
    found = by_code(result.counterfactuals)
    assert found["INTERVIEW_LATER"].reachable is False
    assert not any(
        item.reachable for item in result.counterfactuals if item.code != "LOWER_AMOUNT"
    )


def test_income_named_in_the_promise_is_rounded_against_the_customer() -> None:
    """Um quinto de 1.000,01 não cai em centavos: arredondar para baixo prometeria demais."""
    result = simulate(315, 315, Decimal(500), Decimal("1000.01"))
    assert by_code(result.counterfactuals)["SCORE_FOR_APPROVAL"].params["min_income"] == Decimal(
        "200.01"
    )


def test_change_that_leaves_the_income_jump_standing_is_not_promised() -> None:
    """Gastar menos resolveria o score, mas a renda que saltou ainda passaria por uma pessoa."""
    declared = profile("6000", despesas="4000")
    score = CREDIT_POLICY.score_after(450, declared)

    def promises(*flags: str) -> set[str]:
        result = simulate(
            score,
            450,
            Decimal(1000),
            Decimal(5000),
            declaration=Declaration(declared, flags),
        )
        return set(by_code(result.counterfactuals))

    assert "LOWER_EXPENSES" in promises()
    assert "LOWER_EXPENSES" not in promises(FLAG_INCOME_JUMP)


# ----------------------------------------------------------------- exatidão


@settings(max_examples=300)
@given(st.one_of(refusable_cases(), st.tuples(scores, money_or_zero, money, profiles)))
def test_reachable_counterfactuals_are_true(case) -> None:
    base, current, requested, declared = case
    result = simulate(base, base, current, requested, declared)

    def outcome(score: int, amount: Decimal, declaration: Declaration | None) -> str:
        return evaluate_increase(
            score, current, amount, base_score=base, declaration=declaration
        ).outcome

    declaration = Declaration(declared, CREDIT_POLICY.declaration_flags(declared))
    for item in result.counterfactuals:
        if not item.reachable:
            continue
        params = item.params
        if item.code == "LOWER_AMOUNT":
            assert outcome(result.score_after, params["amount"], declaration) == "approved"
        elif item.code == "LOWER_EXPENSES":
            changed = FinancialProfile(
                **{**declared.__dict__, "despesas": params["expenses"]}
            )
            flags = CREDIT_POLICY.declaration_flags(changed)
            score = CREDIT_POLICY.score_after(base, changed)
            assert outcome(score, requested, Declaration(changed, flags)) == "approved"
            # Exato: um centavo a mais de despesa e o score já não chega.
            worse = FinancialProfile(
                **{**declared.__dict__, "despesas": params["expenses"] + Decimal("0.01")}
            )
            assert CREDIT_POLICY.ceiling_for(CREDIT_POLICY.score_after(base, worse)) < requested
        elif item.code == "CLEAR_DEBTS":
            changed = FinancialProfile(**{**declared.__dict__, "tem_dividas": False})
            flags = CREDIT_POLICY.declaration_flags(changed)
            score = CREDIT_POLICY.score_after(base, changed)
            assert outcome(score, requested, Declaration(changed, flags)) == "approved"
        elif item.code in ("SCORE_FOR_APPROVAL", "SCORE_FOR_REVIEW"):
            points = params["interview_points"]
            assert points <= CREDIT_POLICY.interview_points_max
            assert CREDIT_POLICY.blend(base, points) >= params["target_score"]
            assert CREDIT_POLICY.blend(base, points - 1) < params["target_score"]
            expected = "approved" if item.code == "SCORE_FOR_APPROVAL" else "pending_review"
            assert outcome(params["target_score"], requested, None) == expected


@settings(max_examples=300)
@given(refusable_cases())
def test_promised_interview_really_gets_there(case) -> None:
    """Quem faz a entrevista prometida, com a renda mínima e os pontos mínimos, é aprovado."""
    base, current, requested, declared = case
    before = by_code(simulate(base, base, current, requested).counterfactuals)
    promise = before.get("SCORE_FOR_APPROVAL")
    if promise is None or not promise.reachable:
        return
    income = max(promise.params["min_income"], declared.renda_mensal)
    # Vínculo, dependentes e dívidas no máximo; a despesa é a maior que ainda rende o resto.
    from_income = max(1, promise.params["interview_points"] - 500)
    exact = income * CREDIT_POLICY.income_weight / from_income - 1
    spending = min(income, exact).quantize(Decimal("0.01"), rounding=ROUND_FLOOR)
    promised = FinancialProfile(income, "CLT", spending, 0, False)

    result = simulate(base, base, current, requested, promised)
    assert CREDIT_POLICY.interview_points(promised).total >= promise.params["interview_points"]
    assert result.outcome == "approved"


def test_score_without_an_interview_is_not_broken_down() -> None:
    """O seed só traz o score pronto: dividi-lo em fatores seria inventar."""
    assert score_factors(720, None) == ()
    assert simulate(720, 720, Decimal(8000), Decimal(20000)).factors == ()


@given(scores, profiles)
def test_factors_add_up_to_the_score(base, declared) -> None:
    total = sum(factor.points for factor in score_factors(base, declared))
    if CREDIT_POLICY.interview_points(declared).total == 0:
        # O piso em zero absorve o que faltaria: só aqui a soma fica abaixo do score.
        assert total <= CREDIT_POLICY.score_after(base, declared) + 1
        return
    assert abs(total - CREDIT_POLICY.score_after(base, declared)) <= 1


@given(scores, st.none() | profiles)
def test_no_factor_passes_its_own_maximum(base, declared) -> None:
    for factor in score_factors(base, declared):
        assert abs(factor.points) <= factor.max_points


# --------------------------------------------------------------------- textos


@pytest.mark.parametrize(
    ("previous", "declared", "pt", "en"),
    [
        (
            # Patricia: a queda de 160 pontos era explicada por "seu vínculo CLT contribuiu".
            920,
            profile("8000", "CLT", "4000", 2),
            "O que mais pesou contra: despesas que consomem 50% da sua renda e o número de "
            "dependentes.",
            "What counted against you the most: expenses that take up 50% of your income and "
            "your number of dependents.",
        ),
        (
            # Maria desempregada: a causa real, a renda, nem era citada.
            315,
            profile("100", "DESEMPREGADO", "5000", 2),
            "O que mais pesou contra: despesas maiores que a sua renda e estar sem trabalho no "
            "momento.",
            "What counted against you the most: expenses higher than your income and being out "
            "of work at the moment.",
        ),
        (
            315,
            profile("5000", "APOSENTADO", "2500"),
            "O que mais ajudou: sua aposentadoria e não ter dependentes.",
            "What helped the most: your pension and having no dependents.",
        ),
    ],
)
def test_score_change_names_the_real_cause(previous, declared, pt, en) -> None:
    current = CREDIT_POLICY.score_after(previous, declared)
    with use_locale("pt-BR"):
        assert describe_score_change(previous, current, declared) == pt
    with use_locale("en"):
        assert describe_score_change(previous, current, declared) == en


@pytest.mark.parametrize("locale", ["pt-BR", "en"])
@given(
    base=scores,
    current=money_or_zero,
    requested=st.none() | money,
    declared=st.none() | profiles,
    available=st.none() | st.just(LATER),
)
def test_every_text_renders_in_both_languages(
    locale, base, current, requested, declared, available
) -> None:
    result = simulate(
        base, base, current, requested, declared, interview_available_from=available
    )
    with use_locale(locale):
        texts = [item.text for item in result.counterfactuals]
        texts += [factor.label for factor in result.factors]
    for text in texts:
        assert text and "{" not in text and "—" not in text
        # Dinheiro no formato do idioma, nunca o `Decimal` cru.
        for amount in re.findall(r"R\$ ([\d.,]+\d)", text):
            separator = "," if locale == "pt-BR" else "."
            assert re.search(rf"\{separator}\d\d$", amount), text


def test_simulating_later_dates_use_brasilia() -> None:
    late_night = datetime(2027, 1, 30, 1, tzinfo=UTC)
    result = simulate(
        315, 315, Decimal(500), None, profile(), interview_available_from=late_night
    )
    note = by_code(result.counterfactuals)["INTERVIEW_LATER"]
    with use_locale("pt-BR"):
        assert "29/01/2027" in note.text
