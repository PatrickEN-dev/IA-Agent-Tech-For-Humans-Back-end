"""Criação e evolução do esquema do banco.

São dois caminhos, para dois tipos de banco:

- o descartável (demo e testes) é apagado e recriado direto dos modelos;
- o que tem dado de verdade só muda por migração, aplicada no boot.

O recriado também recebe o carimbo da última migração. Sem ele, ligar a persistência depois
faria a primeira migração tentar criar tabelas que já existem.
"""

from functools import lru_cache
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import Connection, inspect, text

from src.db.models import Base

MIGRATIONS_DIR = Path(__file__).parent / "migrations"


def alembic_config(connection: Connection | None = None) -> Config:
    config = Config()
    config.set_main_option("script_location", MIGRATIONS_DIR.as_posix())
    # `env.py` usa esta conexão em vez de abrir outra: a migração roda dentro da nossa transação.
    config.attributes["connection"] = connection
    return config


class UnversionedDatabase(RuntimeError):
    """O banco tem as tabelas, mas nasceu antes das migrações: não dá para saber de que forma."""


@lru_cache
def _scripts() -> ScriptDirectory:
    return ScriptDirectory.from_config(alembic_config())


def recreate(connection: Connection) -> None:
    """Apaga tudo e cria de novo, já carimbado na última migração."""
    connection.execute(text("DROP TABLE IF EXISTS alembic_version"))
    Base.metadata.drop_all(connection)
    Base.metadata.create_all(connection)
    MigrationContext.configure(connection).stamp(_scripts(), "head")


def upgrade(connection: Connection) -> None:
    """Aplica as migrações que faltam, preservando os dados."""
    tables = inspect(connection).get_table_names()
    if "clients" in tables and "alembic_version" not in tables:
        raise UnversionedDatabase(
            "Este banco foi criado antes das migracoes. Se os dados podem ser descartados, "
            "rode `python scripts/seed.py --reset`."
        )
    command.upgrade(alembic_config(connection), "head")
