"""Modelo relacional do Banco Ágil.

Substitui os CSVs. Os nomes das colunas que vieram deles seguem os originais
(`limite_atual`, `novo_limite_solicitado`) para que o seed e a documentação do desafio
continuem legíveis; as colunas novas são em inglês. O que muda é onde o dado vive e quem
garante a consistência.

Toda mudança aqui precisa de uma migração em `src/db/migrations/versions`: um teste compara
as duas e falha se uma delas ficar para trás.
"""

from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    JSON,
    Boolean,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from src.country import CountryCode
from src.db.types import Money, UtcDateTime
from src.models.domain import AgentCallOutcome, CaseKind, DecidedBy, DecisionKind, Origin
from src.policy.credit_policy import Outcome
from src.utils import clock


def utcnow() -> datetime:
    return clock.now_utc()


class Base(DeclarativeBase):
    pass


class ClientModel(Base):
    __tablename__ = "clients"

    # A chave da conta: um CPF, ou o Customer ID de um americano ("AG48271936").
    cpf: Mapped[str] = mapped_column(String(11), primary_key=True)
    # De onde vêm a moeda, a política e os textos desta conta.
    country: Mapped[CountryCode] = mapped_column(
        String(2), nullable=False, default="BR", server_default="BR"
    )
    nome: Mapped[str] = mapped_column(String(120), nullable=False)
    data_nascimento: Mapped[str] = mapped_column(String(10), nullable=False)
    score: Mapped[int] = mapped_column(Integer, nullable=False)
    # O score antes de qualquer entrevista. A combinação parte sempre dele; partir do score já
    # combinado fazia a mesma resposta repetida subir o cliente de faixa a cada vez.
    base_score: Mapped[int] = mapped_column(Integer, nullable=False)
    limite_atual: Mapped[Decimal] = mapped_column(Money, nullable=False)
    # Sobe a cada decisão. A escrita só vale se a versão lida ainda for a atual.
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    # Preenchidos pelo auto-cadastro; nulos para os clientes vindos do seed.
    email: Mapped[str | None] = mapped_column(String(160), nullable=True)
    cidade: Mapped[str | None] = mapped_column(String(120), nullable=True)
    uf: Mapped[str | None] = mapped_column(String(2), nullable=True)
    cep: Mapped[str | None] = mapped_column(String(8), nullable=True)

    # "seed", "signup" ou "sandbox". Distingue os clientes do seed (usados como personas) dos
    # criados pelo visitante, para que a listagem de personas não exponha contas de terceiros.
    origem: Mapped[str] = mapped_column(String(20), nullable=False, default="seed")
    is_demo_persona: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    # Cópia privada de uma persona: de quem, para qual sessão e até quando. A sessão entra
    # como hash porque o id dela é uma credencial, e credencial não se guarda em claro.
    persona_cpf: Mapped[str | None] = mapped_column(
        String(11), ForeignKey("clients.cpf", ondelete="CASCADE"), nullable=True
    )
    sandbox_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    sandbox_expires_at: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)

    criado_em: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=utcnow)
    atualizado_em: Mapped[datetime] = mapped_column(
        UtcDateTime, nullable=False, default=utcnow, onupdate=utcnow
    )

    __table_args__ = (
        Index("ix_clients_is_demo_persona", "is_demo_persona"),
        Index("ix_clients_sandbox_expires_at", "sandbox_expires_at"),
        UniqueConstraint("sandbox_key", name="uq_clients_sandbox_key"),
    )


class ScoreLimitModel(Base):
    """A tabela de teto publicada pelo banco (o `score_limite.csv` do desafio).

    Quem decide é `CreditPolicy.bands`, que tem versão. O seed confere que as duas são iguais.
    """

    __tablename__ = "score_limits"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    score_min: Mapped[int] = mapped_column(Integer, nullable=False)
    score_max: Mapped[int] = mapped_column(Integer, nullable=False)
    limite: Mapped[Decimal] = mapped_column(Money, nullable=False)

    __table_args__ = (UniqueConstraint("score_min", "score_max", name="uq_score_range"),)


class ScoreEventModel(Base):
    """Cada entrevista declarada, com as respostas e se ela contou para o score.

    Sem as respostas, "seu score subiu" é uma afirmação que o sistema não consegue justificar
    depois. As que não contaram também ficam: declarações que se contradizem são um sinal que
    a pessoa que analisa o pedido precisa ver.
    """

    __tablename__ = "score_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    cpf_cliente: Mapped[str] = mapped_column(
        String(11), ForeignKey("clients.cpf", ondelete="CASCADE"), nullable=False
    )
    score_anterior: Mapped[int] = mapped_column(Integer, nullable=False)
    score_novo: Mapped[int] = mapped_column(Integer, nullable=False)
    origem: Mapped[str] = mapped_column(String(30), nullable=False)
    criado_em: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=utcnow)

    declared_income: Mapped[Decimal] = mapped_column(Money, nullable=False)
    declared_expenses: Mapped[Decimal] = mapped_column(Money, nullable=False)
    employment_type: Mapped[str] = mapped_column(String(20), nullable=False)
    # Nulo onde a pergunta não é feita: um zero seria uma resposta inventada.
    dependents: Mapped[int | None] = mapped_column(Integer, nullable=True)
    has_debts: Mapped[bool] = mapped_column(Boolean, nullable=False)
    interview_score: Mapped[int] = mapped_column(Integer, nullable=False)
    scored: Mapped[bool] = mapped_column(Boolean, nullable=False)
    flags: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)

    __table_args__ = (Index("ix_score_events_cpf", "cpf_cliente"),)


class LimitRequestModel(Base):
    """O registro de cada decisão de crédito: aumento, redução ou entrevista.

    Guarda as entradas e a regra que decidiu, não um texto pronto: é o que permite explicar a
    decisão depois, no idioma de quem pergunta.
    """

    __tablename__ = "limit_requests"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    # O número que o cliente recebe. Sorteado, para não revelar quantos pedidos existem nem
    # permitir adivinhar o do vizinho.
    protocol: Mapped[str] = mapped_column(String(20), nullable=False)
    cpf_cliente: Mapped[str] = mapped_column(
        String(11), ForeignKey("clients.cpf", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[DecisionKind] = mapped_column(String(20), nullable=False)
    data_hora_solicitacao: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)

    # Limite antes e depois. Entre decisões seguidas do mesmo cliente, um encadeia no outro.
    limite_atual: Mapped[Decimal] = mapped_column(Money, nullable=False)
    limit_after: Mapped[Decimal] = mapped_column(Money, nullable=False)
    # Nulo na entrevista, que não pede valor nenhum.
    novo_limite_solicitado: Mapped[Decimal | None] = mapped_column(Money, nullable=True)
    status_pedido: Mapped[Outcome] = mapped_column(String(20), nullable=False)

    policy_version: Mapped[str] = mapped_column(String(20), nullable=False)
    rule_id: Mapped[str] = mapped_column(String(40), nullable=False)
    reason_codes: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    ceiling: Mapped[Decimal] = mapped_column(Money, nullable=False)
    score_before: Mapped[int] = mapped_column(Integer, nullable=False)
    score_after: Mapped[int] = mapped_column(Integer, nullable=False)
    base_score: Mapped[int] = mapped_column(Integer, nullable=False)
    # A entrevista que sustentava o score naquele momento.
    score_event_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("score_events.id", ondelete="SET NULL"), nullable=True
    )
    # Alertas que valiam sobre ela, inclusive os levantados por declarações posteriores.
    declaration_flags: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)

    origin: Mapped[Origin] = mapped_column(String(20), nullable=False)
    idempotency_key: Mapped[str | None] = mapped_column(String(80), nullable=True)
    decided_by: Mapped[DecidedBy] = mapped_column(String(20), nullable=False)
    # Nulo enquanto o pedido espera uma pessoa.
    decided_at: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)
    analyst_reason: Mapped[str | None] = mapped_column(String(500), nullable=True)
    customer_reason: Mapped[str | None] = mapped_column(String(500), nullable=True)

    __table_args__ = (
        UniqueConstraint("protocol", name="uq_limit_requests_protocol"),
        # Por cliente, e não global: uma chave repetida por outro cliente não pode devolver a
        # decisão alheia.
        UniqueConstraint("cpf_cliente", "idempotency_key", name="uq_limit_requests_idempotency"),
        # Um pedido em análise por vez, garantido pelo banco: conferir no código deixava dois
        # pedidos simultâneos passarem juntos pela conferência.
        Index(
            "uq_limit_requests_open_review",
            "cpf_cliente",
            unique=True,
            sqlite_where=text("status_pedido = 'pending_review'"),
            postgresql_where=text("status_pedido = 'pending_review'"),
        ),
    )


class SupportCaseModel(Base):
    """Um pedido para falar com uma pessoa, ou um relato de roubo ou fraude.

    Fica fora de `limit_requests` porque não decide crédito: não tem valor, regra nem resultado.
    """

    __tablename__ = "support_cases"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    protocol: Mapped[str] = mapped_column(String(20), nullable=False)
    cpf_cliente: Mapped[str] = mapped_column(
        String(11), ForeignKey("clients.cpf", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[CaseKind] = mapped_column(String(20), nullable=False)
    # A decisão de crédito mais recente, para quem atender já saber do que se trata.
    related_protocol: Mapped[str | None] = mapped_column(String(20), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)
    # Quando o cliente disse que não precisa mais. Vazio enquanto o caso está aberto.
    closed_at: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)

    __table_args__ = (
        UniqueConstraint("protocol", name="uq_support_cases_protocol"),
        # Quem repete o pedido recebe o mesmo protocolo, e não uma fila de casos iguais. Depois de
        # encerrado ele fica no histórico, e o próximo pedido abre outro.
        Index(
            "uq_support_cases_open",
            "cpf_cliente",
            "kind",
            unique=True,
            sqlite_where=text("closed_at IS NULL"),
            postgresql_where=text("closed_at IS NULL"),
        ),
    )


class AgentTokenModel(Base):
    """O acesso que o cliente deu a um assistente de fora (MCP).

    O token só aparece uma vez, na resposta que o cria. Aqui fica o hash: quem ler o banco não
    consegue agir por ninguém. A conversa em que ele nasceu também entra como hash, porque o
    acesso não pode durar mais do que ela.
    """

    __tablename__ = "agent_tokens"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    cpf_cliente: Mapped[str] = mapped_column(
        String(11), ForeignKey("clients.cpf", ondelete="CASCADE"), nullable=False
    )
    session_key: Mapped[str] = mapped_column(String(64), nullable=False)
    # O maior limite que uma proposta deste acesso pode pedir.
    max_amount: Mapped[Decimal] = mapped_column(Money, nullable=False)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)

    __table_args__ = (
        UniqueConstraint("token_hash", name="uq_agent_tokens_token_hash"),
        Index("ix_agent_tokens_cpf", "cpf_cliente"),
    )


class AgentCallModel(Base):
    """Cada ferramenta que o assistente chamou e o que aconteceu, para o cliente conferir.

    Sem os argumentos: a lista é para saber o que foi feito, e o texto deles vem de fora.
    """

    __tablename__ = "agent_calls"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    token_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("agent_tokens.id", ondelete="CASCADE"), nullable=False
    )
    tool: Mapped[str] = mapped_column(String(64), nullable=False)
    outcome: Mapped[AgentCallOutcome] = mapped_column(String(10), nullable=False)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=utcnow)

    __table_args__ = (Index("ix_agent_calls_token_id", "token_id"),)
