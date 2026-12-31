"""O país da conta, e a entrevista sem a pergunta dos dependentes.

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-30
"""

import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Tudo o que já existe é brasileiro.
    op.add_column(
        "clients", sa.Column("country", sa.String(2), nullable=False, server_default="BR")
    )
    # O SQLite só tira um NOT NULL recriando a tabela, e apagar a antiga zeraria o `score_event_id` das
    # decisões (ON DELETE SET NULL). Trocar a coluna por outra chega ao mesmo lugar nos dois bancos.
    op.add_column("score_events", sa.Column("dependents_told", sa.Integer))
    op.execute("UPDATE score_events SET dependents_told = dependents")
    op.drop_column("score_events", "dependents")
    op.alter_column("score_events", "dependents_told", new_column_name="dependents")


def downgrade() -> None:
    # A versão anterior mostraria dólares como reais. A coluna dos dependentes pode seguir aceitando
    # nulo: aquela versão sempre escreve um número.
    op.execute("DELETE FROM score_events WHERE dependents IS NULL")
    op.execute("DELETE FROM clients WHERE country <> 'BR'")
    op.drop_column("clients", "country")
