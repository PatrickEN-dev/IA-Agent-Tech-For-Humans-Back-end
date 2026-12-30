"""Acesso do assistente do cliente: os tokens e o registro do que foi feito com eles.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-30
"""

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "agent_tokens",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("token_hash", sa.String(64), nullable=False),
        sa.Column(
            "cpf_cliente",
            sa.String(11),
            sa.ForeignKey("clients.cpf", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("session_key", sa.String(64), nullable=False),
        # Dinheiro em centavos inteiros.
        sa.Column("max_amount", sa.BigInteger, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("token_hash", name="uq_agent_tokens_token_hash"),
    )
    op.create_index("ix_agent_tokens_cpf", "agent_tokens", ["cpf_cliente"])

    op.create_table(
        "agent_calls",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column(
            "token_id",
            sa.Integer,
            sa.ForeignKey("agent_tokens.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("tool", sa.String(64), nullable=False),
        sa.Column("outcome", sa.String(10), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_agent_calls_token_id", "agent_calls", ["token_id"])


def downgrade() -> None:
    op.drop_table("agent_calls")
    op.drop_table("agent_tokens")
