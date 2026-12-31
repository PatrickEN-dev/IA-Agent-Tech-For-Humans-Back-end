"""O formato público de uma decisão, de uma simulação e de um caso em análise.

É a tradução do domínio para o JSON do contrato, e o único lugar que a faz: chat, REST e
qualquer outro canal mostram a mesma decisão do mesmo jeito. Os textos saem no idioma de quem
está lendo, porque a decisão guarda códigos e não frases.
"""

from collections.abc import Iterable
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from src.country import CountryCode, Currency, country_for_version
from src.models.domain import DecidedBy, Decision, DecisionKind, Origin, ReviewCase
from src.models.money import Money, MoneyOut
from src.models.schemas import MAX_MESSAGE_PAYLOAD, InterviewRequest, LocalizedRequest
from src.policy.credit_policy import Outcome
from src.policy.explanation import (
    Counterfactual,
    Factor,
    Simulation,
    explain,
    principal_reasons,
)


class ReasonView(BaseModel):
    code: str
    text: str


class PrincipalReasonView(BaseModel):
    code: str
    label: str


class FactorView(BaseModel):
    code: str
    label: str
    points: float
    max_points: float


class CounterfactualView(BaseModel):
    code: str
    text: str
    reachable: bool


class DecisionView(BaseModel):
    protocol: str
    # O país e a moeda da conta. Todo valor daqui está nela.
    country: CountryCode
    currency: Currency
    kind: DecisionKind
    outcome: Outcome
    requested: MoneyOut | None
    limit_before: MoneyOut
    limit_after: MoneyOut
    score_before: int
    score_after: int
    ceiling: MoneyOut
    # O fim da faixa que vai direto para uma pessoa. Nulo se o score não dá direito a ela.
    review_limit: MoneyOut | None
    policy_version: str
    rule_id: str
    decided_by: DecidedBy
    analyst_reason: str | None
    origin: Origin
    created_at: datetime
    reasons: list[ReasonView]
    # Os motivos principais de uma recusa do sistema. Só vêm em uma conta americana.
    principal_reasons: list[PrincipalReasonView]
    factors: list[FactorView]
    counterfactuals: list[CounterfactualView]
    can_request_review: bool

    @classmethod
    def of(cls, decision: Decision) -> "DecisionView":
        return cls(**_decision_fields(decision))


class DecisionList(BaseModel):
    items: list[DecisionView]


class ReviewRequest(LocalizedRequest):
    """O cliente contesta uma recusa. O motivo é opcional; quem confere o tamanho é o serviço."""

    reason: str | None = Field(default=None, max_length=MAX_MESSAGE_PAYLOAD)


class DossierItemView(BaseModel):
    label: str
    value: str


class ReviewCaseView(DecisionView):
    customer_name: str
    dossier: list[DossierItemView]
    # O mesmo número que o dossiê mostra por extenso, para a tela comparar com o pedido.
    authority: MoneyOut

    @classmethod
    def of_case(cls, case: ReviewCase) -> "ReviewCaseView":
        return cls(
            **_decision_fields(case.decision),
            customer_name=case.customer_name,
            dossier=[DossierItemView(label=i.label, value=i.value) for i in case.dossier],
            authority=case.authority,
        )


class ReviewCaseList(BaseModel):
    items: list[ReviewCaseView]


class ReviewDecisionRequest(LocalizedRequest):
    decision: Literal["approve", "reject"]
    # O cliente lê este motivo. Vazio ou longo demais, quem recusa é o serviço, com o texto certo.
    reason: str = Field(..., max_length=MAX_MESSAGE_PAYLOAD)


class SimulateRequest(LocalizedRequest):
    requested_limit: Money | None = None
    profile: InterviewRequest | None = None


class NextBandView(BaseModel):
    score: int
    limit: MoneyOut
    points_missing: int


class BestCaseView(BaseModel):
    score: int
    ceiling: MoneyOut


class SimulationView(BaseModel):
    country: CountryCode
    currency: Currency
    score_now: int
    score_after: int
    ceiling_now: MoneyOut
    ceiling_after: MoneyOut
    # Como `ceiling_after`, vale para o score simulado.
    review_limit: MoneyOut | None
    outcome: Outcome | None
    factors: list[FactorView]
    next_band: NextBandView | None
    best_case: BestCaseView
    counterfactuals: list[CounterfactualView]

    @classmethod
    def of(cls, simulation: Simulation) -> "SimulationView":
        band, best = simulation.next_band, simulation.best_case
        country = country_for_version(simulation.policy_version)
        return cls(
            country=country.code,
            currency=country.currency,
            score_now=simulation.score_now,
            score_after=simulation.score_after,
            ceiling_now=simulation.ceiling_now,
            ceiling_after=simulation.ceiling_after,
            review_limit=country.policy.review_limit(simulation.score_after),
            outcome=simulation.outcome,
            factors=_factors(simulation.factors),
            next_band=(
                NextBandView(
                    score=band.score, limit=band.limit, points_missing=band.points_missing
                )
                if band
                else None
            ),
            best_case=BestCaseView(score=best.score, ceiling=best.ceiling),
            counterfactuals=_counterfactuals(simulation.counterfactuals),
        )


def _factors(factors: Iterable[Factor]) -> list[FactorView]:
    return [
        FactorView(
            code=factor.code,
            label=factor.label,
            points=float(factor.points),
            max_points=float(factor.max_points),
        )
        for factor in factors
    ]


def _counterfactuals(items: Iterable[Counterfactual]) -> list[CounterfactualView]:
    return [
        CounterfactualView(code=item.code, text=item.text, reachable=item.reachable)
        for item in items
    ]


def _decision_fields(decision: Decision) -> dict:
    explanation = explain(decision)
    country = country_for_version(decision.policy_version)
    return {
        "protocol": decision.protocol,
        "country": country.code,
        "currency": country.currency,
        "kind": decision.kind,
        "outcome": decision.outcome,
        "requested": decision.requested,
        "limit_before": decision.limit_before,
        "limit_after": decision.limit_after,
        "score_before": decision.score_before,
        "score_after": decision.score_after,
        "ceiling": decision.ceiling,
        "review_limit": country.policy.review_limit(decision.score_after),
        "policy_version": decision.policy_version,
        "rule_id": decision.rule_id,
        "decided_by": decision.decided_by,
        "analyst_reason": decision.analyst_reason,
        "origin": decision.origin,
        "created_at": decision.created_at,
        "reasons": [ReasonView(code=r.code, text=r.text) for r in explanation.reasons],
        "principal_reasons": [
            PrincipalReasonView(code=r.code, label=r.label) for r in principal_reasons(decision)
        ],
        "factors": _factors(explanation.factors),
        "counterfactuals": _counterfactuals(explanation.counterfactuals),
        "can_request_review": decision.can_request_review,
    }
