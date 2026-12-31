"""O formato público da conversa. Os sinais são tipados: nenhum cliente precisa ler o texto."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from src.conversation.session import AgentType, Expects, State
from src.country import CountryCode, Currency, DateOrder
from src.i18n import Locale
from src.models.credit_schemas import DecisionView
from src.models.domain import Origin, VisitorAccount
from src.models.money import MoneyOut
from src.models.schemas import MAX_MESSAGE_PAYLOAD, RedirectAction
from src.observability.trace import DecidedBy, StepKind, StepStatus

SessionId = Field(default=None, max_length=64)


class InitRequest(BaseModel):
    locale: Locale | None = None
    # O da tela. Só vale quando este pedido abre a sessão, e sem ele a sessão é brasileira.
    country: CountryCode | None = None


class ChatRequest(BaseModel):
    session_id: str | None = SessionId
    message: str = Field(..., max_length=MAX_MESSAGE_PAYLOAD)
    locale: Locale | None = None
    country: CountryCode | None = None
    # Sorteado no cliente e repetido no reenvio: o mesmo id recebe a mesma resposta.
    client_message_id: str | None = Field(default=None, min_length=8, max_length=64)


class ActionRequest(BaseModel):
    session_id: str | None = SessionId
    decision: Literal["confirm", "reject"]
    locale: Locale | None = None
    country: CountryCode | None = None


class DemoLoginRequest(BaseModel):
    session_id: str | None = SessionId
    persona_id: str = Field(..., min_length=1, max_length=32)
    locale: Locale | None = None
    country: CountryCode | None = None


class DemoResetRequest(BaseModel):
    session_id: str = Field(..., max_length=64)
    locale: Locale | None = None


class OfferView(BaseModel):
    intent: str


class ProposedActionView(BaseModel):
    id: str
    type: Literal["limit_increase", "limit_decrease", "profile_update"]
    current: MoneyOut | None
    proposed: MoneyOut | None
    expected_outcome: Literal["approved", "pending_review", "denied"] | None
    expires_at: datetime
    origin: Origin
    country: CountryCode
    currency: Currency


class InsightView(BaseModel):
    code: str
    message: str
    action: str | None


class TraceStepView(BaseModel):
    kind: StepKind
    label: str
    detail: str
    ms: float | None
    status: StepStatus


class ModelUsageView(BaseModel):
    calls: int
    model: str | None
    input_tokens: int
    output_tokens: int
    cost_usd: float


class TraceView(BaseModel):
    """Como o turno foi decidido. É `TurnTrace.to_dict()`, com nome e tipo para quem lê a API."""

    request_id: str
    locale: Locale
    total_ms: float
    decided_by: DecidedBy
    steps: list[TraceStepView]
    llm: ModelUsageView
    policy_version: str | None


class SessionSignals(BaseModel):
    """O que vale para a sessão agora. A resposta de um turno e o snapshot dizem o mesmo."""

    session_id: str
    revision: int
    # Os códigos, e não `str`: assim o documento OpenAPI diz ao front todos os valores que existem.
    state: State
    authenticated: bool
    locale: Locale
    # O país da conta, e antes do login o da tela. Os valores da conversa estão em `currency`.
    country: CountryCode
    currency: Currency
    # A ordem que a última pergunta pediu para uma data: `mdy` é mês, dia e ano.
    date_order: DateOrder
    # Primeiro nome do cliente identificado.
    user_name: str | None = None
    # Sem ela, a tela não mostra "Seus dados", "Reiniciar minha demo" nem "Conectar sua IA".
    account: VisitorAccount | None = None
    current_agent: AgentType
    available_actions: list[str] = []
    expects: Expects | None = None
    pending_offer: OfferView | None = None
    proposed_action: ProposedActionView | None = None


class ChatResponse(SessionSignals):
    message: str
    message_id: str
    decision: DecisionView | None = None
    insight: InsightView | None = None
    trace: TraceView | None = None
    # Só no turno que fez o login.
    token: str | None = None
    # Mantido para clientes antigos; os novos usam `pending_offer`.
    redirect_suggestion: RedirectAction | None = None


class MessageView(BaseModel):
    id: str
    role: Literal["user", "assistant"]
    content: str
    created_at: datetime
    # O idioma em que esta mensagem foi escrita: a conversa pode ter mudado de idioma depois.
    locale: Locale
    decision: DecisionView | None = None
    insight: InsightView | None = None
    trace: TraceView | None = None


class SessionSnapshot(SessionSignals):
    messages: list[MessageView] = []
