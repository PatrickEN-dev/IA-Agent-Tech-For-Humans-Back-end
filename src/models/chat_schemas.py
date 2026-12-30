"""O formato público da conversa. Os sinais são tipados: nenhum cliente precisa ler o texto."""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from src.i18n import Locale
from src.models.credit_schemas import DecisionView
from src.models.domain import Origin, VisitorAccount
from src.models.money import MoneyOut
from src.models.schemas import MAX_MESSAGE_PAYLOAD, RedirectAction

SessionId = Field(default=None, max_length=64)


class InitRequest(BaseModel):
    locale: Locale | None = None


class ChatRequest(BaseModel):
    session_id: str | None = SessionId
    message: str = Field(..., max_length=MAX_MESSAGE_PAYLOAD)
    locale: Locale | None = None
    # Sorteado no cliente e repetido no reenvio: o mesmo id recebe a mesma resposta.
    client_message_id: str | None = Field(default=None, min_length=8, max_length=64)


class ActionRequest(BaseModel):
    session_id: str | None = SessionId
    decision: Literal["confirm", "reject"]
    locale: Locale | None = None


class DemoLoginRequest(BaseModel):
    session_id: str | None = SessionId
    persona_id: str = Field(..., min_length=1, max_length=32)
    locale: Locale | None = None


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


class InsightView(BaseModel):
    code: str
    message: str
    action: str | None


class SessionSignals(BaseModel):
    """O que vale para a sessão agora. A resposta de um turno e o snapshot dizem o mesmo."""

    session_id: str
    revision: int
    state: str
    authenticated: bool
    locale: Locale
    # Primeiro nome do cliente identificado.
    user_name: str | None = None
    # Sem ela, a tela não mostra "Seus dados", "Reiniciar minha demo" nem "Conectar sua IA".
    account: VisitorAccount | None = None
    current_agent: str
    available_actions: list[str] = []
    expects: str | None = None
    pending_offer: OfferView | None = None
    proposed_action: ProposedActionView | None = None


class ChatResponse(SessionSignals):
    message: str
    message_id: str
    decision: DecisionView | None = None
    insight: InsightView | None = None
    trace: dict[str, Any] | None = None
    # Só no turno que fez o login.
    token: str | None = None
    # Mantido para clientes antigos; os novos usam `pending_offer`.
    redirect_suggestion: RedirectAction | None = None


class MessageView(BaseModel):
    id: str
    role: Literal["user", "assistant"]
    content: str
    created_at: datetime
    decision: DecisionView | None = None
    trace: dict[str, Any] | None = None


class SessionSnapshot(SessionSignals):
    messages: list[MessageView] = []
