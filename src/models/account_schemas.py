"""A cópia dos dados que o cliente leva.

As chaves são em inglês e estáveis, porque quem lê o arquivo pode ser outro programa. Os textos
de cada decisão saem no idioma do pedido.
"""

from datetime import datetime

from pydantic import BaseModel

from src.country import CountryCode, Currency, country_of
from src.country.document import mask_document
from src.models.credit_schemas import DecisionView, ReasonView
from src.models.domain import (
    AccountData,
    AgentAccessRecord,
    AgentCallOutcome,
    CaseKind,
    Client,
    Decision,
    ScoreEvent,
    SupportCase,
)
from src.models.money import MoneyOut
from src.policy.explanation import Reason
from src.utils import clock


class ProfileView(BaseModel):
    # "sandbox" é a cópia privada de uma persona; "signup", a conta que o visitante abriu.
    kind: str
    # Todo valor desta cópia está na moeda da conta.
    country: CountryCode
    currency: Currency
    # Mascarado: com a data de nascimento ao lado, o CPF inteiro abriria a conta de novo depois
    # que a sessão acabasse, e quem levou a cópia pode não ser quem é dono dela.
    cpf: str
    name: str
    birth_date: str
    email: str | None
    city: str | None
    state: str | None
    postal_code: str | None
    score: int
    base_score: int | None
    current_limit: MoneyOut
    opened_at: datetime | None

    @classmethod
    def of(cls, client: Client) -> "ProfileView":
        return cls(
            kind=client.origem,
            country=client.country,
            currency=country_of(client.country).currency,
            cpf=mask_document(client.cpf),
            name=client.nome,
            birth_date=client.data_nascimento,
            email=client.email,
            city=client.cidade,
            state=client.uf,
            postal_code=client.cep,
            score=client.score,
            base_score=client.base_score,
            current_limit=client.limite_atual,
            opened_at=client.created_at,
        )


class InterviewView(BaseModel):
    declared_at: datetime
    monthly_income: MoneyOut
    monthly_expenses: MoneyOut
    employment: str
    # Nulo em uma conta americana, onde a pergunta não é feita.
    dependents: int | None
    has_debts: bool
    interview_points: int
    # Falso quando a entrevista ficou registrada, mas não contou para o score.
    scored: bool
    score_before: int
    score_after: int
    alerts: list[ReasonView]

    @classmethod
    def of(cls, event: ScoreEvent) -> "InterviewView":
        profile = event.profile
        return cls(
            declared_at=event.criado_em,
            monthly_income=profile.renda_mensal,
            monthly_expenses=profile.despesas,
            employment=profile.tipo_emprego,
            dependents=profile.num_dependentes,
            has_debts=profile.tem_dividas,
            interview_points=event.interview_score,
            scored=event.scored,
            score_before=event.score_anterior,
            score_after=event.score_novo,
            alerts=[ReasonView(code=flag, text=Reason(flag).text) for flag in event.flags],
        )


class ExportedDecision(DecisionView):
    # O que o cliente escreveu ao pedir a revisão. Na tela ele não aparece; aqui, sim.
    customer_reason: str | None
    decided_at: datetime | None

    @classmethod
    def of(cls, decision: Decision) -> "ExportedDecision":
        return cls(
            **DecisionView.of(decision).model_dump(),
            customer_reason=decision.customer_reason,
            decided_at=decision.decided_at,
        )


class AssistantCallView(BaseModel):
    tool: str
    at: datetime
    outcome: AgentCallOutcome


class AssistantAccessView(BaseModel):
    granted_at: datetime
    expires_at: datetime
    revoked_at: datetime | None
    max_amount: MoneyOut
    calls: list[AssistantCallView]

    @classmethod
    def of(cls, access: AgentAccessRecord) -> "AssistantAccessView":
        return cls(
            granted_at=access.granted_at,
            expires_at=access.expires_at,
            revoked_at=access.revoked_at,
            max_amount=access.max_amount,
            calls=[
                AssistantCallView(tool=call.tool, at=call.at, outcome=call.outcome)
                for call in access.calls
            ],
        )


class SupportCaseView(BaseModel):
    protocol: str
    kind: CaseKind
    opened_at: datetime
    # Vazio enquanto o caso está aberto.
    closed_at: datetime | None
    related_protocol: str | None

    @classmethod
    def of(cls, case: SupportCase) -> "SupportCaseView":
        return cls(
            protocol=case.protocol,
            kind=case.kind,
            opened_at=case.created_at,
            closed_at=case.closed_at,
            related_protocol=case.related_protocol,
        )


class AccountDataView(BaseModel):
    exported_at: datetime
    profile: ProfileView
    interviews: list[InterviewView]
    decisions: list[ExportedDecision]
    # Vazia quando nenhum assistente de fora teve acesso: a chave aparece sempre, para o cliente
    # não ficar sem saber.
    assistant_access: list[AssistantAccessView]
    support_cases: list[SupportCaseView]

    @classmethod
    def of(cls, data: AccountData) -> "AccountDataView":
        return cls(
            exported_at=clock.now_utc(),
            profile=ProfileView.of(data.client),
            interviews=[InterviewView.of(event) for event in data.interviews],
            decisions=[ExportedDecision.of(decision) for decision in data.decisions],
            assistant_access=[AssistantAccessView.of(each) for each in data.agent_accesses],
            support_cases=[SupportCaseView.of(each) for each in data.support_cases],
        )
