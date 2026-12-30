"""Ambiente do Alembic.

Dentro do app a conexão já vem pronta (`src/db/schema.py`). Pela linha de comando, a URL sai
das mesmas settings do app, para não existir uma segunda configuração de banco.
"""

import asyncio

from alembic import context
from sqlalchemy import Connection
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from src.config import get_settings
from src.db.models import Base


def _run(connection: Connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=Base.metadata,
        compare_type=True,
        # O SQLite não altera coluna no lugar, só recriando a tabela.
        render_as_batch=connection.dialect.name == "sqlite",
    )
    with context.begin_transaction():
        context.run_migrations()


async def _run_from_settings() -> None:
    engine = create_async_engine(get_settings().database_url, poolclass=NullPool)
    async with engine.begin() as connection:
        await connection.run_sync(_run)
    await engine.dispose()


def _run_offline() -> None:
    """Só imprime o SQL (`alembic upgrade head --sql`), sem conectar em nada."""
    dialect = make_url(get_settings().database_url).get_backend_name()
    context.configure(
        dialect_name=dialect,
        target_metadata=Base.metadata,
        compare_type=True,
        literal_binds=True,
    )
    with context.begin_transaction():
        context.run_migrations()


if context.is_offline_mode():
    _run_offline()
elif (existing := context.config.attributes.get("connection")) is not None:
    _run(existing)
else:
    asyncio.run(_run_from_settings())
