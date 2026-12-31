"""Por que a decisão foi essa, e o que a mudaria.

Nada aqui é escrito por um modelo nem estimado: cada motivo é um código que a política
gravou, cada fator é uma parcela do próprio score, e cada contrafactual sai da fórmula
invertida e é conferido rodando a política de novo. Uma explicação que a regra não confirma
não é mostrada.

Os códigos e os números ficam separados do texto, que só é montado na leitura: a mesma
decisão pode ser lida em português hoje e em inglês amanhã.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from src.country import country_for_version, policy_for_version
from src.i18n import t
from src.policy.credit_policy import (
    CLOSED_BY_CUSTOMER,
    CREDIT_POLICY,
    FLAG_INCOME_JUMP,
    CreditPolicy,
    Declaration,
    Evaluation,
    FinancialProfile,
    Outcome,
    best_approvable_amount,
    evaluate_increase,
)
from src.utils.clock import date_here
from src.utils.formatting import format_date, format_money

if TYPE_CHECKING:
    from src.models.domain import Decision

CENT = Decimal("0.01")

# O que tirou menos pontos do que isto não é um motivo principal, e uma lista maior não ajuda ninguém.
_LEAST_LOSS = Decimal(5)
_MOST_REASONS = 4
_WORK_REASONS = {"SELF_EMPLOYED": "self_employed", "NO_INCOME": "no_income"}


def _render(key: str, params: Mapping[str, object]) -> str:
    """Texto no idioma do turno, com dinheiro e data já no formato dele."""

    def display(value: object) -> Any:
        if isinstance(value, Decimal):
            return format_money(value)
        if isinstance(value, datetime):
            return format_date(date_here(value))
        return format_date(value) if isinstance(value, date) else value

    return t(key, **{name: display(value) for name, value in params.items()})


@dataclass(frozen=True)
class Reason:
    code: str
    params: Mapping[str, object] = field(default_factory=dict)

    @property
    def text(self) -> str:
        return _render(f"policy.reason.{self.code}", self.params)


@dataclass(frozen=True)
class PrincipalReason:
    """Um motivo principal de uma recusa: um fator que tirou pontos, e nunca "o score"."""

    code: str
    params: Mapping[str, object] = field(default_factory=dict)

    @property
    def label(self) -> str:
        return _render(f"policy.principal.{self.code}", self.params)


@dataclass(frozen=True)
class Factor:
    """Uma parcela do score. A soma das parcelas é o próprio score."""

    code: str
    points: Decimal
    max_points: Decimal

    @property
    def label(self) -> str:
        return t(f"policy.factor.{self.code}")


@dataclass(frozen=True)
class Counterfactual:
    """Uma mudança que daria outro resultado. `reachable` diz se ela é possível hoje."""

    code: str
    reachable: bool
    params: Mapping[str, object] = field(default_factory=dict)
    variant: str | None = None

    @property
    def text(self) -> str:
        key = f"policy.counterfactual.{self.code}"
        return _render(f"{key}.{self.variant}" if self.variant else key, self.params)


@dataclass(frozen=True)
class Explanation:
    reasons: tuple[Reason, ...]
    factors: tuple[Factor, ...]
    counterfactuals: tuple[Counterfactual, ...]


@dataclass(frozen=True)
class NextBand:
    score: int
    limit: Decimal
    points_missing: int


@dataclass(frozen=True)
class BestCase:
    """O que a melhor entrevista possível daria. Pode ser pior que o score de hoje."""

    score: int
    ceiling: Decimal


@dataclass(frozen=True)
class Simulation:
    score_now: int
    score_after: int
    ceiling_now: Decimal
    ceiling_after: Decimal
    outcome: Outcome | None
    factors: tuple[Factor, ...]
    next_band: NextBand | None
    best_case: BestCase
    counterfactuals: tuple[Counterfactual, ...]
    # A política da conta. Diz também o país e a moeda dos valores daqui.
    policy_version: str


# ------------------------------------------------------------------- fatores


def _history_factor(base_score: int, policy: CreditPolicy) -> Factor:
    weight = Decimal(policy.history_weight) / 10
    return Factor("history", base_score * weight, 1000 * weight)


def score_factors(
    base_score: int,
    profile: FinancialProfile | None,
    policy: CreditPolicy = CREDIT_POLICY,
) -> tuple[Factor, ...]:
    """Decompõe o score em parcelas na escala do próprio score.

    Sem entrevista não há o que decompor: o score veio pronto do histórico, e qualquer divisão
    dele seria inventada. Um fator que não vale ponto nenhum é uma pergunta que ninguém fez.
    """
    if profile is None:
        return ()

    points = policy.interview_points(profile)
    interview = Decimal(policy.interview_weight) / 10

    def share(code: str, value: Decimal | int, maximum: int) -> Factor:
        scaled = (Decimal(value) * interview).quantize(Decimal("0.1"))
        return Factor(code, scaled, maximum * interview)

    factors = (
        _history_factor(base_score, policy),
        share("income", points.income, policy.income_points_max),
        share("employment", points.employment, max(policy.employment_points.values())),
        share("dependents", points.dependents, max(policy.dependents_points)),
        share("debts", points.debts, policy.debt_free_points),
    )
    return tuple(factor for factor in factors if factor.max_points)


def describe_score_change(
    previous: int,
    current: int,
    profile: FinancialProfile,
    policy: CreditPolicy = CREDIT_POLICY,
) -> str:
    """Uma frase com o que mais pesou, coerente com a direção da mudança.

    Quando o score cai, a causa é onde se perdeu mais ponto em relação ao máximo do fator.
    Ordenar pelo peso absoluto dizia que o vínculo CLT "contribuiu" para uma queda de 160.
    """
    points = policy.interview_points(profile)
    gains = {
        "income": points.income,
        "employment": Decimal(points.employment),
        "dependents": Decimal(points.dependents),
        "debts": Decimal(points.debts),
    }
    maximum = {
        "income": policy.income_points_max,
        "employment": max(policy.employment_points.values()),
        "dependents": max(policy.dependents_points),
        "debts": policy.debt_free_points,
    }
    lost = {code: maximum[code] - value for code, value in gains.items()}
    if current >= previous:
        # O que seria motivo de uma recusa não é elogiado: quem passou a trabalhar por conta própria lia
        # que isso ajudou, e a recusa seguinte dava o mesmo fato como razão.
        blamed = _names_reasons(policy)
        ranked = {
            code: value
            for code, value in gains.items()
            if value > 0 and not (blamed and lost[code] > _least_lost(policy))
        }
        key, side = "policy.moved.up", "gain"
    else:
        ranked = {code: value for code, value in lost.items() if value > _least_lost(policy)}
        key, side = "policy.moved.down", "loss"

    top = sorted(ranked, key=lambda code: ranked[code], reverse=True)[:2]
    if not top:
        return ""
    phrases = [_factor_phrase(code, side, profile) for code in top]
    return t(key, factors=t("interview.and").join(phrases))


def _names_reasons(policy: CreditPolicy) -> bool:
    return country_for_version(policy.version).names_reasons


def _least_lost(policy: CreditPolicy) -> Decimal:
    """Quantos pontos da entrevista um fator precisa ter perdido para ser a causa de uma queda.

    Onde a recusa diz os motivos, o corte é o dela. Sem ele, uma renda de 2,5 vezes os gastos, que só
    perde um quarto de ponto, aparecia ao lado da dívida como o que mais pesou.
    """
    if not _names_reasons(policy):
        return Decimal(0)
    return _LEAST_LOSS * 10 / policy.interview_weight


def _factor_phrase(code: str, side: str, profile: FinancialProfile) -> str:
    if code == "employment":
        return t(f"policy.moved.employment.{profile.tipo_emprego.upper()}")
    if code == "income" and side == "loss":
        if profile.renda_mensal == 0:
            return t("policy.moved.loss.no_income")
        if profile.despesas > profile.renda_mensal:
            return t("policy.moved.loss.expenses_above_income")
        percent = round(100 * profile.despesas / profile.renda_mensal)
        return t("policy.moved.loss.income", percent=percent)
    if code == "dependents" and side == "gain" and profile.num_dependentes == 0:
        return t("policy.moved.gain.no_dependents")
    return t(f"policy.moved.{side}.{code}")


# ----------------------------------------------------------- contrafactuais


@dataclass(frozen=True)
class _Case:
    """A situação que as contrafactuais tentam mudar."""

    score: int
    base_score: int
    current_limit: Decimal
    requested: Decimal | None
    declaration: Declaration | None
    interview_from: datetime | None
    policy: CreditPolicy

    def evaluate(
        self, *, score: int, requested: Decimal, declaration: Declaration | None
    ) -> Evaluation:
        return evaluate_increase(
            score,
            self.current_limit,
            requested,
            base_score=self.base_score,
            declaration=declaration,
            policy=self.policy,
        )


def _score_target(case: _Case, code: str, target: int, **params: object) -> Counterfactual:
    """Quanto a entrevista precisaria render para o score chegar no alvo, e se ela rende."""
    policy = case.policy
    needed = policy.interview_points_needed(case.base_score, target)
    params |= {"target_score": target, "score": case.score}
    if needed > policy.interview_points_max:
        params["best_score"] = policy.best_interview_score(case.base_score)
        return Counterfactual(code, False, params, "unreachable")
    if case.interview_from is not None:
        params["date"] = case.interview_from
        return Counterfactual(code, False, params, "later")
    params |= {"interview_points": needed, "interview_max": policy.interview_points_max}
    return Counterfactual(code, True, params, "reachable")


def _profile_changes(case: _Case, requested: Decimal, target: int) -> list[Counterfactual]:
    """Uma resposta só que, diferente, aprovaria o pedido: a despesa ou a dívida."""
    declaration, policy = case.declaration, case.policy
    if declaration is None:
        return []
    profile = declaration.profile
    changes: list[tuple[str, FinancialProfile, dict[str, object]]] = []

    points = policy.interview_points(profile)
    others = points.employment + points.dependents + points.debts
    income_needed = policy.interview_points_needed(case.base_score, target) - others
    if 0 < income_needed <= policy.income_points_max:
        # renda * 30 / (despesas + 1) >= pontos, resolvido para despesas, em centavos.
        exact = profile.renda_mensal * policy.income_weight / income_needed - 1
        expenses = (exact // CENT) * CENT
        if 0 <= expenses < profile.despesas:
            changes.append(
                (
                    "LOWER_EXPENSES",
                    replace(profile, despesas=expenses),
                    {"expenses": expenses, "current_expenses": profile.despesas},
                )
            )
    if profile.tem_dividas:
        changes.append(("CLEAR_DEBTS", replace(profile, tem_dividas=False), {}))

    found: list[Counterfactual] = []
    for code, changed, params in changes:
        score = policy.score_after(case.base_score, changed)
        # A renda não muda aqui, então o alerta de salto que já existia continua valendo.
        jump = tuple(flag for flag in declaration.flags if flag == FLAG_INCOME_JUMP)
        flags = (*policy.declaration_flags(changed), *jump)
        evaluation = case.evaluate(
            score=score, requested=requested, declaration=Declaration(changed, flags)
        )
        if evaluation.outcome == "approved":
            params |= {"requested": requested, "target_score": score}
            found.append(Counterfactual(code, case.interview_from is None, params))
    return found


def _counterfactuals(case: _Case) -> tuple[Counterfactual, ...]:
    policy = case.policy
    if case.requested is None:
        following = policy.next_band(case.score)
        if following is None:
            return ()
        ceilings = {"ceiling": policy.ceiling_for(case.score), "next_limit": following.limit}
        return (_score_target(case, "NEXT_BAND", following.score_min, **ceilings),)

    requested = case.requested
    now = case.evaluate(score=case.score, requested=requested, declaration=case.declaration)
    if now.outcome in ("approved", "already_covered"):
        return ()

    found: list[Counterfactual] = []
    offer = best_approvable_amount(
        case.score,
        case.current_limit,
        base_score=case.base_score,
        declaration=case.declaration,
        policy=policy,
    )
    if offer is not None:
        found.append(Counterfactual("LOWER_AMOUNT", True, {"amount": offer}))

    if requested <= policy.ceiling_for(case.score):
        # Cabe no teto: o que falta é a conferência da declaração, não score.
        return tuple(found)

    target = policy.min_score_for(requested)
    if target is None:
        top = policy.bands[-1].limit
        params = {"requested": requested, "top_limit": top}
        found.append(Counterfactual("ABOVE_TOP_BAND", False, params))
    else:
        found.append(
            _score_target(
                case,
                "SCORE_FOR_APPROVAL",
                target,
                requested=requested,
                min_income=_income_that_covers(requested, policy),
            )
        )
        found.extend(_profile_changes(case, requested, target))

    review = policy.min_score_for_review(requested)
    if now.outcome == "denied" and review is not None and (target is None or review < target):
        found.append(_score_target(case, "SCORE_FOR_REVIEW", review, requested=requested))
    return tuple(found)


def _income_that_covers(requested: Decimal, policy: CreditPolicy) -> Decimal:
    """Menor renda que não levaria o pedido para conferência pela regra do múltiplo."""
    exact = requested / policy.max_limit_per_income
    cents = (exact // CENT) * CENT
    return cents if cents == exact else cents + CENT


# ------------------------------------------------------- explicar e simular


def explain(decision: "Decision") -> Explanation:
    """Motivos, fatores e o que mudaria uma decisão já gravada.

    Usa só o que a decisão guardou, nunca o estado atual do cliente: a pergunta é por que
    aquela resposta foi dada, não o que o banco responderia hoje.
    """
    policy = policy_for_version(decision.policy_version)
    declaration = decision.declaration
    score = decision.score_after if decision.kind == "interview" else decision.score_before

    facts = {
        "requested": decision.requested,
        "limit": decision.limit_before,
        "score": score,
        "ceiling": decision.ceiling,
        "review_limit": decision.ceiling * policy.review_multiplier,
        "review_min_score": policy.review_min_score,
        "income_multiple": policy.max_limit_per_income,
        "cooldown_days": policy.interview_cooldown.days,
    }
    reasons = tuple(Reason(code, facts) for code in decision.reason_codes)
    factors = score_factors(
        decision.base_score, declaration.profile if declaration else None, policy
    )
    open_question = decision.outcome in ("denied", "pending_review")
    closed_by_customer = bool(CLOSED_BY_CUSTOMER.intersection(decision.reason_codes))
    if decision.kind != "interview" and (closed_by_customer or not open_question):
        return Explanation(reasons, factors, ())

    case = _Case(
        score=score,
        base_score=decision.base_score,
        current_limit=decision.limit_before,
        requested=decision.requested,
        declaration=declaration,
        interview_from=_next_interview(declaration, decision.created_at, policy),
        policy=policy,
    )
    return Explanation(reasons, factors, _counterfactuals(case))


def principal_reasons(decision: "Decision") -> tuple[PrincipalReason, ...]:
    """Os motivos principais de uma recusa, do maior para o menor.

    São os fatores que mais tiraram pontos, porque "não atingiu o score" não diz a ninguém o que
    aconteceu. Vazio onde o país não os pede (`Country.names_reasons`), como no Brasil, e na recusa de
    uma pessoa: quem decidiu foi ela, e não os pontos.
    """
    country = country_for_version(decision.policy_version)
    if not (country.names_reasons and decision.can_request_review):
        return ()
    policy = country.policy
    profile = decision.declaration.profile if decision.declaration else None
    # Quem nunca fez a entrevista tem um fator só, o histórico.
    factors = score_factors(decision.base_score, profile, policy) or (
        _history_factor(decision.base_score, policy),
    )
    lost = [(factor.max_points - factor.points, factor.code) for factor in factors]
    ranked = sorted((item for item in lost if item[0] >= _LEAST_LOSS), key=lambda item: -item[0])
    reasons = [PrincipalReason(_principal_code(code, profile)) for _, code in ranked]
    top = policy.bands[-1].limit
    if decision.requested is not None and decision.requested > top:
        reasons.insert(0, PrincipalReason("above_highest_limit", {"limit": top}))
    # Sem renda, a comparação com os gastos e o trabalho dizem a mesma coisa.
    return tuple({reason.code: reason for reason in reasons}.values())[:_MOST_REASONS]


def _principal_code(factor: str, profile: FinancialProfile | None) -> str:
    if profile is None:
        return factor
    if factor == "employment":
        return _WORK_REASONS[profile.tipo_emprego.upper()]
    return "no_income" if factor == "income" and profile.renda_mensal == 0 else factor


def _next_interview(
    declaration: Declaration | None, at: datetime, policy: CreditPolicy
) -> datetime | None:
    if declaration is None or declaration.declared_at is None:
        return None
    available = declaration.declared_at + policy.interview_cooldown
    return available if available > at else None


def simulate(
    score: int,
    base_score: int,
    current_limit: Decimal,
    requested: Decimal | None = None,
    profile: FinancialProfile | None = None,
    *,
    declaration: Declaration | None = None,
    interview_available_from: datetime | None = None,
    policy: CreditPolicy = CREDIT_POLICY,
) -> Simulation:
    """O que aconteceria, pela mesma política da decisão real, sem gravar nada.

    `profile` responde "e se eu fizesse a entrevista com estes dados?". `declaration` é a
    entrevista que já sustenta o score de hoje, quando existe.
    """
    score_after = score
    if profile is not None:
        previous_income = declaration.profile.renda_mensal if declaration else None
        declaration = Declaration(profile, policy.declaration_flags(profile, previous_income))
        score_after = policy.score_after(base_score, profile)

    case = _Case(
        score=score_after,
        base_score=base_score,
        current_limit=current_limit,
        requested=requested,
        declaration=declaration,
        interview_from=interview_available_from,
        policy=policy,
    )
    outcome = None
    if requested is not None:
        outcome = case.evaluate(
            score=score_after, requested=requested, declaration=declaration
        ).outcome

    counterfactuals = _counterfactuals(case)
    if profile is not None and interview_available_from is not None:
        note = Counterfactual("INTERVIEW_LATER", False, {"date": interview_available_from})
        counterfactuals = (note, *counterfactuals)

    following = policy.next_band(score_after)
    best = policy.best_interview_score(base_score)
    return Simulation(
        score_now=score,
        score_after=score_after,
        ceiling_now=policy.ceiling_for(score),
        ceiling_after=policy.ceiling_for(score_after),
        outcome=outcome,
        factors=score_factors(base_score, declaration.profile if declaration else None, policy),
        next_band=(
            NextBand(following.score_min, following.limit, following.score_min - score_after)
            if following
            else None
        ),
        best_case=BestCase(best, policy.ceiling_for(best)),
        counterfactuals=counterfactuals,
        policy_version=policy.version,
    )
