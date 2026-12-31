"""O formato público do acesso de um assistente externo, e o que as ferramentas dele recebem.

As entradas das ferramentas usam `float` com faixa, e não o `Money` das rotas: o esquema do
`Decimal` vira "número ou texto com expressão regular", que vários modelos não sabem preencher. O
serviço converte e recusa fração de centavo do mesmo jeito.
"""

from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, Field

from src.country import CountryCode, Currency
from src.models.domain import AgentCallOutcome, Decision, DecisionKind, Origin
from src.models.money import MAX_MONEY, Money, MoneyOut
from src.policy.credit_policy import (
    MAX_DEPENDENTS,
    EmploymentCode,
    FinancialProfile,
    Outcome,
)

AgentScope = Literal["read", "propose"]

# ------------------------------------------------------------------ rotas do cliente


class AgentAccessRequest(BaseModel):
    session_id: str | None = Field(default=None, max_length=64)
    max_amount: Money


class AgentCallView(BaseModel):
    tool: str
    at: datetime
    outcome: AgentCallOutcome


class AgentAccessView(BaseModel):
    """Sem acesso ativo, `max_amount` e `expires_at` são nulos."""

    url: str
    country: CountryCode
    currency: Currency
    scopes: list[AgentScope] = ["read", "propose"]
    max_amount: MoneyOut | None = None
    # O que a tela sugere como máximo. Nulo se nenhum aumento seria aprovado ou analisado hoje.
    suggested_max: MoneyOut | None = None
    expires_at: datetime | None = None
    calls: list[AgentCallView] = []


class AgentAccessCreated(AgentAccessView):
    # A única resposta que leva o token.
    token: str


# ------------------------------------------------------------------ entradas das ferramentas

# Na moeda da conta, que cada resposta informa em `currency`.
# `strict`: um `true` não vira 1,00, e "9000" entre aspas volta como erro que o modelo corrige.
_TOP = float(MAX_MONEY)
Amount = Annotated[float, Field(gt=0, le=_TOP, allow_inf_nan=False, strict=True)]
AmountOrZero = Annotated[float, Field(ge=0, le=_TOP, allow_inf_nan=False, strict=True)]


class DeclaredProfile(BaseModel):
    # A docstring vai no esquema da ferramenta, e quem a lê é o modelo.
    """The customer's finances, as the interview would ask them, in the currency of the account."""

    monthly_income: AmountOrZero
    monthly_expenses: AmountOrZero
    employment: EmploymentCode = Field(
        description="Accounts in BRL use CLT, FORMAL, PUBLICO, APOSENTADO, AUTONOMO, MEI or "
        "DESEMPREGADO. Accounts in USD use the other codes."
    )
    dependents: Annotated[int, Field(ge=0, le=MAX_DEPENDENTS, strict=True)] | None = Field(
        default=None,
        description="Required for an account in BRL. An account in USD is never asked about "
        "dependents, and sending them there is refused.",
    )
    has_debts: Annotated[bool, Field(strict=True)]

    def to_domain(self) -> FinancialProfile:
        return FinancialProfile(
            renda_mensal=Decimal(str(self.monthly_income)),
            despesas=Decimal(str(self.monthly_expenses)),
            tipo_emprego=self.employment,
            num_dependentes=self.dependents,
            tem_dividas=self.has_debts,
        )


# ------------------------------------------------------------------ saídas das ferramentas


class CreditSummary(BaseModel):
    # Sem nome, documento ou data de nascimento: nada aqui identifica o cliente para o modelo. É
    # comentário porque a docstring iria no esquema da ferramenta, que é em inglês.

    # O servidor é um só para todos os clientes, então cada resposta diz em que moeda está.
    currency: Currency
    limit: MoneyOut
    ceiling: MoneyOut
    score: int
    best_approvable_limit: MoneyOut | None
    interview_can_help: bool
    next_interview_at: datetime | None
    request_in_review: str | None
    max_proposal: MoneyOut


class DecisionBrief(BaseModel):
    protocol: str
    kind: DecisionKind
    outcome: Outcome
    requested: MoneyOut | None
    limit_before: MoneyOut
    limit_after: MoneyOut
    origin: Origin
    created_at: datetime

    @classmethod
    def of(cls, decision: Decision) -> "DecisionBrief":
        return cls.model_validate(decision, from_attributes=True)


class DecisionHistory(BaseModel):
    currency: Currency
    items: list[DecisionBrief]


class ProposalView(BaseModel):
    status: Literal["waiting_for_customer"] = "waiting_for_customer"
    currency: Currency
    current_limit: MoneyOut
    proposed_limit: MoneyOut
    expected_outcome: Literal["approved", "pending_review"]
    expires_at: datetime
    note: str


class RequestStatus(BaseModel):
    currency: Currency
    waiting_for_customer: ProposalView | None
    in_review: DecisionBrief | None
    last_decision: DecisionBrief | None
