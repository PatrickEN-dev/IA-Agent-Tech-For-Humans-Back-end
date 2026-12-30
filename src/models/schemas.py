from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, EmailStr, Field

from src.i18n import Locale
from src.models.money import Money, MoneyOrZero, MoneyOut
from src.policy.credit_policy import (
    MAX_DEPENDENTS,
    EmploymentType,
    LimitStanding,
    RequestOutcome,
)

# Teto absoluto do payload; o limite "amigavel" (max_message_length) e tratado no orquestrador
# com uma resposta de chat, nao com erro 422.
MAX_MESSAGE_PAYLOAD = 10_000


class LocalizedRequest(BaseModel):
    """Um pedido que pode dizer o idioma da tela, que vale mais que o do navegador."""

    locale: Locale | None = None


class AuthRequest(BaseModel):
    cpf: str = Field(..., min_length=11, max_length=14)
    birthdate: date
    user_message: str | None = Field(default=None, max_length=MAX_MESSAGE_PAYLOAD)


class AuthResponse(BaseModel):
    authenticated: bool
    token: str | None = None
    redirect_intent: str | None = None
    remaining_attempts: int


class CreditLimitResponse(BaseModel):
    cpf: str
    # Limite efetivamente concedido ao cliente, persistido.
    current_limit: MoneyOut
    # Teto que o score sustenta hoje. Nao existe "disponivel": o MVP nao tem extrato
    # de compras, entao inventar um percentual seria mentir para o cliente.
    max_limit_for_score: MoneyOut
    score: int
    # Acima do teto acontece: o limite foi concedido com um score maior que o de hoje.
    standing: LimitStanding
    # A entrevista levaria a um teto maior e conta para o score hoje.
    interview_can_help: bool


class LimitIncreaseRequest(BaseModel):
    new_limit: Money


class LimitIncreaseResponse(BaseModel):
    cpf: str
    requested_limit: MoneyOut
    status: RequestOutcome
    # Limite depois da decisao: muda quando o pedido e aprovado.
    current_limit: MoneyOut
    max_limit_for_score: MoneyOut
    message: str
    offer_interview: bool = False
    interview_message: str | None = None
    protocol: str
    # Em uma recusa, o maior valor que seria aprovado na hora.
    counter_offer: MoneyOut | None = None


class InterviewRequest(BaseModel):
    renda_mensal: MoneyOrZero
    tipo_emprego: EmploymentType
    despesas: MoneyOrZero
    num_dependentes: int = Field(..., ge=0, le=MAX_DEPENDENTS)
    tem_dividas: bool


class InterviewResponse(BaseModel):
    cpf: str
    previous_score: int
    new_score: int
    # Score que a entrevista sozinha produziu, antes de ser combinado com o historico.
    interview_score: int
    score_factors: dict[str, float]
    # A entrevista nao muda o limite, so o teto que o score sustenta.
    current_limit: MoneyOut
    max_limit_for_score: MoneyOut
    recommendation: str
    redirect_to: str
    # Falso quando a entrevista ficou registrada sem contar, dentro do intervalo de 30 dias.
    scored: bool
    next_interview_at: datetime
    protocol: str


class ExchangeRateResponse(BaseModel):
    from_currency: str
    to_currency: str
    rate: float
    # Mesmo valor de `as_of`, mantido para quem ja lia este campo.
    timestamp: datetime
    # Quando o provedor publicou a taxa, e nao quando perguntamos.
    as_of: datetime
    source: Literal["live", "cached", "stale", "fallback"]
    amount: MoneyOut | None = None
    converted: MoneyOut | None = None
    message: str


class RedirectAction(BaseModel):
    should_redirect: bool = False
    target_agent: str | None = None
    reason: str | None = None
    suggested_action: str | None = None


class UnifiedChatRequest(BaseModel):
    session_id: str | None = Field(default=None, max_length=64)
    message: str = Field(..., max_length=MAX_MESSAGE_PAYLOAD)


class UnifiedChatResponse(BaseModel):
    session_id: str
    message: str
    state: str
    authenticated: bool = False
    token: str | None = None
    # Primeiro nome do cliente autenticado, para o front personalizar a interface
    user_name: str | None = None
    current_agent: str
    available_actions: list[str] = []
    redirect_suggestion: RedirectAction | None = None


GoalCode = Literal["denied", "review", "approved", "at_ceiling"]


class DemoPersona(BaseModel):
    """Cliente de demonstração pronto, para entrar em um clique."""

    id: str
    nome: str
    primeiro_nome: str
    cpf: str
    cpf_formatado: str
    data_nascimento: str
    score: int
    limite_atual: MoneyOut
    max_limit_for_score: MoneyOut
    # Uma linha explicando o que esse perfil demonstra ("score alto, pedidos aprovados").
    perfil: str
    # O mesmo, em um código estável: o front escolhe o roteiro por ele, e não pela frase.
    goal_code: GoalCode


class DemoPersonasResponse(BaseModel):
    demo_mode: bool
    signup_enabled: bool
    aviso: str
    personas: list[DemoPersona]


class DemoLoginRequest(BaseModel):
    session_id: str | None = Field(default=None, max_length=64)
    persona_id: str = Field(..., min_length=1, max_length=32)


class SignupRequest(BaseModel):
    nome: str = Field(..., min_length=3, max_length=120)
    # Vazio significa "gere um CPF válido para mim".
    cpf: str | None = Field(default=None, max_length=14)
    data_nascimento: date
    email: EmailStr | None = None
    cep: str | None = Field(default=None, max_length=9)
    session_id: str | None = Field(default=None, max_length=64)


class SignupResponse(BaseModel):
    cpf: str
    cpf_formatado: str
    nome: str
    data_nascimento: str
    score: int
    current_limit: MoneyOut
    max_limit_for_score: MoneyOut
    cidade: str | None = None
    uf: str | None = None
    endereco: str | None = None
    # Qual provedor confirmou o CPF e se houve consulta externa de verdade.
    cpf_provider: str
    cpf_verified_externally: bool
    message: str


class SuggestedCpfResponse(BaseModel):
    cpf: str
    cpf_formatado: str
    aviso: str


class AddressResponse(BaseModel):
    cep: str
    logradouro: str | None = None
    bairro: str | None = None
    cidade: str
    uf: str


class SessionSnapshotResponse(BaseModel):
    """Estado da conversa para o front retomar depois de um reload."""

    session_id: str
    state: str
    authenticated: bool
    user_name: str | None = None
    current_agent: str
    available_actions: list[str] = []
    messages: list[dict] = []


class HealthResponse(BaseModel):
    status: Literal["healthy"]
    version: str
    llm_enabled: bool
    demo_mode: bool
    signup_enabled: bool
    cpf_provider: str
    # Contadores de uso: quantos turnos passaram pelo modelo e quantos ficaram só nas
    # regras. É esse número que sustenta a afirmação de custo no README.
    turns_total: int = 0
    llm_turns_total: int = 0
    llm_turn_ratio: float = 0.0
