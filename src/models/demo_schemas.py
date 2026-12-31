"""O JSON das rotas de demonstração."""

from typing import Literal

from pydantic import BaseModel, Field

from src.country import CountryCode
from src.llm.breaker import BreakerState
from src.llm.guard import GuardStatus, GuardVerdict
from src.models.schemas import LocalizedRequest
from src.observability.trace import DecidedBy


class GuardLabScenario(BaseModel):
    id: str
    # O que o código respondeu, e que a reescrita não pode contradizer.
    technical: str


class GuardLabScenarios(BaseModel):
    scenarios: list[GuardLabScenario]


class GuardLabRequest(LocalizedRequest):
    scenario_id: str = Field(..., max_length=40)
    rewrite: str = Field(..., max_length=500)
    country: CountryCode | None = None


class ViolationView(BaseModel):
    rule: str
    excerpt: str


class GuardVerdictView(BaseModel):
    status: GuardStatus
    violations: list[ViolationView]

    @classmethod
    def of(cls, verdict: GuardVerdict) -> "GuardVerdictView":
        return cls(
            status=verdict.status,
            violations=[ViolationView(rule=v.rule, excerpt=v.excerpt) for v in verdict.violations],
        )


class GuardLabResult(BaseModel):
    verdict: GuardVerdictView
    # O que o cliente receberia: a reescrita, se passou, ou o texto do código.
    delivered: str


class GuardCounts(BaseModel):
    passed: int
    rejected: int


class MetricsView(BaseModel):
    # Quantos turnos cabem na janela, e quantos dela já aconteceram.
    window: int
    turns: int
    decided_by: dict[DecidedBy, int]
    p50_ms: float
    p95_ms: float
    llm_calls: int
    llm_cost_usd: float
    guard: GuardCounts
    uptime_s: int
    version: str
    commit: str | None
    model: str | None
    # "disabled" é não ter provedor nenhum configurado.
    breaker: BreakerState | Literal["disabled"]
