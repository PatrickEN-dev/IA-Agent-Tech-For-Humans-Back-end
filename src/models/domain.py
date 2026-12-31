"""Objetos de domínio devolvidos pelos repositórios.

São dataclasses simples, não entidades do SQLAlchemy: os agentes não importam ORM,
então trocar SQLite por Postgres (ou por um mock em teste) não toca em regra de negócio.
"""

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Literal

from src.country import CountryCode
from src.policy.credit_policy import (
    CLOSED_BY_CUSTOMER,
    Declaration,
    FinancialProfile,
    Outcome,
)

DecisionKind = Literal["limit_increase", "limit_decrease", "interview"]
DecidedBy = Literal["policy", "analyst"]
Origin = Literal["chat", "api", "external_agent"]
# sandbox: cópia de um cliente de demonstração. signup: a conta que o visitante abriu.
VisitorAccount = Literal["sandbox", "signup"]
# refused: uma regra disse não. error: algo quebrou do nosso lado.
AgentCallOutcome = Literal["ok", "refused", "error"]


@dataclass
class Client:
    cpf: str
    nome: str
    data_nascimento: str
    score: int
    limite_atual: Decimal
    email: str | None = None
    cidade: str | None = None
    uf: str | None = None
    cep: str | None = None
    origem: str = "seed"
    is_demo_persona: bool = False
    # O score antes de qualquer entrevista. Nulo na criação significa "igual ao score".
    base_score: int | None = None
    # Sobe a cada decisão gravada; é o que a escrita condicional compara.
    version: int = 0
    # Preenchido só na cópia privada de um cliente do seed.
    persona_cpf: str | None = None
    # Decide a moeda, a política e o documento. Não muda enquanto a conta existe.
    country: CountryCode = "BR"
    # Quem preenche é o banco.
    created_at: datetime | None = None

    def __post_init__(self) -> None:
        if self.base_score is None:
            self.base_score = self.score

    @property
    def is_from_seed(self) -> bool:
        """O CPF e a data dele estão no CSV do repositório: qualquer um entra, e ninguém é dono."""
        return self.origem == "seed"

    @property
    def visitor_account(self) -> VisitorAccount | None:
        """Que conta do visitante é esta, ou `None` se os dados não são dele."""
        if self.origem == "sandbox":
            return "sandbox"
        return "signup" if self.origem == "signup" else None

    @property
    def first_name(self) -> str:
        return self.nome.split()[0] if self.nome else ""


@dataclass(frozen=True)
class AgentAccess:
    """O que o cliente autorizou um assistente de fora a fazer nesta conversa."""

    id: int
    token_hash: str = field(repr=False)
    cpf: str = field(repr=False)
    session_key: str = field(repr=False)
    max_amount: Decimal
    expires_at: datetime


@dataclass(frozen=True)
class AgentCall:
    tool: str
    at: datetime
    outcome: AgentCallOutcome


@dataclass(frozen=True)
class AgentAccessRecord:
    """Um acesso dado, valendo ou não, e o que ele fez. É para o cliente ler, então não leva o token."""

    granted_at: datetime
    expires_at: datetime
    revoked_at: datetime | None
    max_amount: Decimal
    calls: list[AgentCall]


@dataclass(frozen=True)
class Decision:
    """O registro de uma decisão de crédito, com tudo o que é preciso para explicá-la depois."""

    protocol: str
    cpf: str
    kind: DecisionKind
    outcome: Outcome
    requested: Decimal | None
    limit_before: Decimal
    limit_after: Decimal
    score_before: int
    score_after: int
    base_score: int
    ceiling: Decimal
    policy_version: str
    rule_id: str
    reason_codes: tuple[str, ...]
    origin: Origin
    created_at: datetime
    decided_by: DecidedBy = "policy"
    decided_at: datetime | None = None
    analyst_reason: str | None = None
    customer_reason: str | None = None
    idempotency_key: str | None = None
    # A entrevista que sustentava o score na hora da decisão, se havia uma.
    declaration: Declaration | None = None
    declaration_id: int | None = None

    @property
    def is_open_review(self) -> bool:
        return self.outcome == "pending_review"

    @property
    def can_request_review(self) -> bool:
        """O cliente pode pedir revisão humana do que a política recusou sozinha, uma vez."""
        return (
            self.kind == "limit_increase"
            and self.outcome == "denied"
            and self.decided_by == "policy"
            and CLOSED_BY_CUSTOMER.isdisjoint(self.reason_codes)
        )


@dataclass(frozen=True)
class DossierItem:
    label: str
    value: str


@dataclass(frozen=True)
class ReviewCase:
    """Um pedido na fila de análise, com os fatos que a pessoa precisa para decidir."""

    decision: Decision
    customer_name: str
    dossier: tuple[DossierItem, ...]
    # O maior valor que quem analisa pode aprovar, com o score de hoje.
    authority: Decimal


@dataclass
class ScoreEvent:
    """Uma entrevista declarada, tenha ela contado para o score ou não."""

    cpf_cliente: str
    score_anterior: int
    score_novo: int
    origem: str
    criado_em: datetime
    profile: FinancialProfile
    interview_score: int
    scored: bool
    flags: tuple[str, ...] = ()
    id: int | None = None


CaseKind = Literal["handoff", "security"]


@dataclass(frozen=True)
class SupportCase:
    """Um pedido para falar com uma pessoa ("handoff") ou um relato de roubo ("security")."""

    protocol: str
    kind: CaseKind
    created_at: datetime
    related_protocol: str | None = None
    closed_at: datetime | None = None

    @property
    def is_open(self) -> bool:
        return self.closed_at is None


@dataclass(frozen=True)
class AccountData:
    """Tudo o que o banco guarda de um cliente, dos dados do cadastro aos casos de atendimento."""

    client: Client
    interviews: list[ScoreEvent]
    decisions: list[Decision]
    agent_accesses: list[AgentAccessRecord]
    support_cases: list[SupportCase]
