from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, StrictBool

from src.country import CountryCode, Currency
from src.i18n import Locale
from src.models.money import Money, MoneyOrZero, MoneyOut
from src.policy.credit_policy import (
    MAX_DEPENDENTS,
    EmploymentCode,
    LimitStanding,
    RequestOutcome,
)

# Teto absoluto do payload; o limite "amigavel" (max_message_length) e tratado pelo motor da
# conversa com uma resposta de chat, nao com erro 422.
MAX_MESSAGE_PAYLOAD = 10_000


class LocalizedRequest(BaseModel):
    """Um pedido que pode dizer o idioma da tela, que vale mais que o do navegador."""

    locale: Locale | None = None


class AuthRequest(BaseModel):
    # Um CPF, ou o ID de um cliente americano: AG31607427 tem 10 caracteres.
    cpf: str = Field(..., min_length=10, max_length=14)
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


# So o `true` do JSON confirma. O Pydantic leria "yes", "on" e 1 como sim, e um sim que muda
# credito nao pode sair de uma conversao.
Confirmation = Annotated[
    StrictBool,
    Field(
        description="Sem `true`, a rota responde o que aconteceria e não grava nada.",
    ),
]


class LimitIncreaseRequest(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {"new_limit": 12000},
                {"new_limit": 12000, "confirm": True, "seen_limit": 8000},
            ]
        }
    )

    new_limit: Money
    confirm: Confirmation = False
    seen_limit: MoneyOrZero | None = Field(
        default=None,
        description=(
            "O `current_limit` que a prévia mostrou. Se o limite mudou desde então, a confirmação "
            "volta 409 e nada é gravado."
        ),
    )


class LimitIncreaseResponse(BaseModel):
    cpf: str
    requested_limit: MoneyOut
    # `needs_confirmation`: nada foi gravado, e `expected_outcome` diz o que o sim daria.
    status: RequestOutcome | Literal["needs_confirmation"]
    expected_outcome: RequestOutcome | None = None
    # Limite depois da decisao: muda quando o pedido e aprovado. Na previa, o de agora.
    current_limit: MoneyOut
    max_limit_for_score: MoneyOut
    message: str
    offer_interview: bool = False
    interview_message: str | None = None
    # So existe depois de gravar.
    protocol: str | None = None
    # Em uma recusa, o maior valor que seria aprovado na hora.
    counter_offer: MoneyOut | None = None


class InterviewRequest(BaseModel):
    renda_mensal: MoneyOrZero
    # Qual destes vale para o cliente depende do país da conta, e quem confere é o serviço.
    tipo_emprego: EmploymentCode
    despesas: MoneyOrZero
    # Obrigatório em uma conta brasileira. Em uma americana ninguém pergunta, e informá-lo é um erro.
    num_dependentes: int | None = Field(default=None, ge=0, le=MAX_DEPENDENTS)
    tem_dividas: bool


class InterviewSubmission(InterviewRequest):
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "renda_mensal": 8000,
                    "tipo_emprego": "CLT",
                    "despesas": 3000,
                    "num_dependentes": 1,
                    "tem_dividas": False,
                    "confirm": True,
                }
            ]
        }
    )

    confirm: Confirmation = False


class InterviewResponse(BaseModel):
    cpf: str
    # `needs_confirmation`: nada foi gravado, e os numeros abaixo sao os que o sim daria.
    status: Literal["needs_confirmation", "scored", "recorded_only"]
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
    # So existe depois de gravar.
    protocol: str | None = None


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


GoalCode = Literal["denied", "review", "approved", "at_ceiling"]


class DemoPersona(BaseModel):
    """Cliente de demonstração pronto, para entrar em um clique."""

    id: str
    nome: str
    primeiro_nome: str
    country: CountryCode
    currency: Currency
    document: str
    document_formatted: str
    # Os nomes antigos do documento, para o front que já está no ar.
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
