"""Esquema inicial: clientes, tabela de teto, entrevistas e decisões.

Usa só tipos do SQLAlchemy, nunca os de `src/db/types.py`: uma migração descreve o banco como
ele era no dia dela, e não pode mudar de sentido quando o código do app mudar.

Revision ID: 0001
Revises:
Create Date: 2026-12-30
"""

import sqlalchemy as sa
from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

OPEN_REVIEW = sa.text("status_pedido = 'pending_review'")


def upgrade() -> None:
    op.create_table(
        "clients",
        sa.Column("cpf", sa.String(11), primary_key=True),
        sa.Column("nome", sa.String(120), nullable=False),
        sa.Column("data_nascimento", sa.String(10), nullable=False),
        sa.Column("score", sa.Integer, nullable=False),
        sa.Column("base_score", sa.Integer, nullable=False),
        # Dinheiro em centavos inteiros.
        sa.Column("limite_atual", sa.BigInteger, nullable=False),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("email", sa.String(160)),
        sa.Column("cidade", sa.String(120)),
        sa.Column("uf", sa.String(2)),
        sa.Column("cep", sa.String(8)),
        sa.Column("origem", sa.String(20), nullable=False),
        sa.Column("is_demo_persona", sa.Boolean, nullable=False),
        sa.Column("persona_cpf", sa.String(11), sa.ForeignKey("clients.cpf", ondelete="CASCADE")),
        sa.Column("sandbox_key", sa.String(64)),
        sa.Column("sandbox_expires_at", sa.DateTime(timezone=True)),
        sa.Column("criado_em", sa.DateTime(timezone=True), nullable=False),
        sa.Column("atualizado_em", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("sandbox_key", name="uq_clients_sandbox_key"),
    )
    op.create_index("ix_clients_is_demo_persona", "clients", ["is_demo_persona"])
    op.create_index("ix_clients_sandbox_expires_at", "clients", ["sandbox_expires_at"])

    op.create_table(
        "score_limits",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("score_min", sa.Integer, nullable=False),
        sa.Column("score_max", sa.Integer, nullable=False),
        sa.Column("limite", sa.BigInteger, nullable=False),
        sa.UniqueConstraint("score_min", "score_max", name="uq_score_range"),
    )

    op.create_table(
        "score_events",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column(
            "cpf_cliente",
            sa.String(11),
            sa.ForeignKey("clients.cpf", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("score_anterior", sa.Integer, nullable=False),
        sa.Column("score_novo", sa.Integer, nullable=False),
        sa.Column("origem", sa.String(30), nullable=False),
        sa.Column("criado_em", sa.DateTime(timezone=True), nullable=False),
        sa.Column("declared_income", sa.BigInteger, nullable=False),
        sa.Column("declared_expenses", sa.BigInteger, nullable=False),
        sa.Column("employment_type", sa.String(20), nullable=False),
        sa.Column("dependents", sa.Integer, nullable=False),
        sa.Column("has_debts", sa.Boolean, nullable=False),
        sa.Column("interview_score", sa.Integer, nullable=False),
        sa.Column("scored", sa.Boolean, nullable=False),
        sa.Column("flags", sa.JSON, nullable=False),
    )
    op.create_index("ix_score_events_cpf", "score_events", ["cpf_cliente"])

    op.create_table(
        "limit_requests",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("protocol", sa.String(20), nullable=False),
        sa.Column(
            "cpf_cliente",
            sa.String(11),
            sa.ForeignKey("clients.cpf", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("data_hora_solicitacao", sa.DateTime(timezone=True), nullable=False),
        sa.Column("limite_atual", sa.BigInteger, nullable=False),
        sa.Column("limit_after", sa.BigInteger, nullable=False),
        sa.Column("novo_limite_solicitado", sa.BigInteger),
        sa.Column("status_pedido", sa.String(20), nullable=False),
        sa.Column("policy_version", sa.String(20), nullable=False),
        sa.Column("rule_id", sa.String(40), nullable=False),
        sa.Column("reason_codes", sa.JSON, nullable=False),
        sa.Column("ceiling", sa.BigInteger, nullable=False),
        sa.Column("score_before", sa.Integer, nullable=False),
        sa.Column("score_after", sa.Integer, nullable=False),
        sa.Column("base_score", sa.Integer, nullable=False),
        sa.Column(
            "score_event_id", sa.Integer, sa.ForeignKey("score_events.id", ondelete="SET NULL")
        ),
        sa.Column("declaration_flags", sa.JSON, nullable=False),
        sa.Column("origin", sa.String(20), nullable=False),
        sa.Column("idempotency_key", sa.String(80)),
        sa.Column("decided_by", sa.String(20), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True)),
        sa.Column("analyst_reason", sa.String(500)),
        sa.Column("customer_reason", sa.String(500)),
        sa.UniqueConstraint("protocol", name="uq_limit_requests_protocol"),
        sa.UniqueConstraint(
            "cpf_cliente", "idempotency_key", name="uq_limit_requests_idempotency"
        ),
    )
    op.create_index(
        "uq_limit_requests_open_review",
        "limit_requests",
        ["cpf_cliente"],
        unique=True,
        sqlite_where=OPEN_REVIEW,
        postgresql_where=OPEN_REVIEW,
    )


def downgrade() -> None:
    op.drop_table("limit_requests")
    op.drop_table("score_events")
    op.drop_table("score_limits")
    op.drop_table("clients")
