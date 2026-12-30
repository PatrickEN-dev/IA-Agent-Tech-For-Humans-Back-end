"""Encerrar um caso de atendimento.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-30
"""

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

_OPEN = sa.text("closed_at IS NULL")


def upgrade() -> None:
    with op.batch_alter_table("support_cases") as table:
        table.add_column(sa.Column("closed_at", sa.DateTime(timezone=True)))
        table.drop_constraint("uq_support_cases_kind", type_="unique")
    # Um caso aberto por tipo. Os encerrados ficam no histórico e não impedem um novo.
    op.create_index(
        "uq_support_cases_open",
        "support_cases",
        ["cpf_cliente", "kind"],
        unique=True,
        sqlite_where=_OPEN,
        postgresql_where=_OPEN,
    )


def downgrade() -> None:
    op.drop_index("uq_support_cases_open", table_name="support_cases")
    # A regra antiga aceita um caso por tipo, então os encerrados não têm onde ficar.
    op.execute("DELETE FROM support_cases WHERE closed_at IS NOT NULL")
    with op.batch_alter_table("support_cases") as table:
        table.drop_column("closed_at")
        table.create_unique_constraint("uq_support_cases_kind", ["cpf_cliente", "kind"])
