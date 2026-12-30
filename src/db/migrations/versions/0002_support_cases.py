"""Casos de atendimento: quem pediu uma pessoa ou relatou roubo e fraude.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-30
"""

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "support_cases",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("protocol", sa.String(20), nullable=False),
        sa.Column(
            "cpf_cliente",
            sa.String(11),
            sa.ForeignKey("clients.cpf", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("related_protocol", sa.String(20)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("protocol", name="uq_support_cases_protocol"),
        sa.UniqueConstraint("cpf_cliente", "kind", name="uq_support_cases_kind"),
    )


def downgrade() -> None:
    op.drop_table("support_cases")
