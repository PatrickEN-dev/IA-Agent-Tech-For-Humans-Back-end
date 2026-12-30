"""Engine e sessão do SQLAlchemy async.

O engine é criado sob demanda (não no import) para que os testes consigam apontar
`DATABASE_URL` para um arquivo temporário depois que `src` já foi importado.
"""

import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

from sqlalchemy import event
from sqlalchemy.engine.interfaces import DBAPIConnection
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import ConnectionPoolEntry

from src.config import get_settings

logger = logging.getLogger(__name__)

# Quanto uma gravação espera a de outro visitante. Menos que o prazo do proxy do front (50 s), para a
# resposta ainda chegar a quem pediu.
_SQLITE_WAIT_MS = 20_000

_engine: AsyncEngine | None = None
_session_factory: async_sessionmaker[AsyncSession] | None = None


def _ensure_sqlite_dir(database_url: str) -> None:
    """SQLite não cria o diretório do arquivo sozinho; o primeiro deploy quebraria."""
    if not database_url.startswith("sqlite"):
        return
    _, _, path_part = database_url.partition(":///")
    if not path_part or path_part == ":memory:":
        return
    Path(path_part).expanduser().parent.mkdir(parents=True, exist_ok=True)


def _configure_sqlite(engine: AsyncEngine) -> None:
    """O SQLite ignora chave estrangeira por padrão, conexão por conexão.

    Sem isto, `ON DELETE CASCADE` só funcionaria no Postgres, e apagar a cópia de um visitante
    deixaria as decisões dela órfãs no banco da demonstração.

    O WAL deixa quem lê e quem grava trabalharem juntos. No modo padrão, consultar o limite
    espera a decisão de outro visitante terminar de gravar. Em `:memory:` ele não tem efeito.

    Quem grava ainda espera a vez, e a fila do SQLite não é justa: com uns quinze visitantes ao mesmo
    tempo, um deles passava dos cinco segundos de espera do padrão e recebia um erro 500 ao entrar.
    Por isso a espera é maior e cada gravação, mais curta. Com `synchronous=NORMAL` o commit em WAL
    não espera o disco: uma queda de energia pode levar as últimas gravações, mas não estraga o banco.
    """

    @event.listens_for(engine.sync_engine, "connect")
    def _on_connect(dbapi_connection: DBAPIConnection, _record: ConnectionPoolEntry) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute(f"PRAGMA busy_timeout={_SQLITE_WAIT_MS}")
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA synchronous=NORMAL")
        cursor.close()


def get_engine() -> AsyncEngine:
    global _engine, _session_factory
    if _engine is None:
        settings = get_settings()
        url = settings.database_url
        _ensure_sqlite_dir(url)
        # `pool_pre_ping` evita a primeira query falhar contra um Postgres que
        # derrubou a conexão ociosa (comum em planos gratuitos).
        # `hide_parameters` tira os valores do texto da exceção: um erro de cadastro duplicado
        # escrevia CPF, nome, nascimento e e-mail em claro no log.
        _engine = create_async_engine(url, pool_pre_ping=True, hide_parameters=True)
        if _engine.dialect.name == "sqlite":
            _configure_sqlite(_engine)
        _session_factory = async_sessionmaker(
            _engine, class_=AsyncSession, expire_on_commit=False
        )
        logger.info("Database engine criado (%s)", url.split("://")[0])
    return _engine


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    get_engine()
    assert _session_factory is not None
    return _session_factory


@asynccontextmanager
async def session_scope() -> AsyncGenerator[AsyncSession, None]:
    """Unidade de trabalho: commit no sucesso, rollback em qualquer exceção."""
    factory = get_session_factory()
    async with factory() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


async def dispose_engine() -> None:
    """Fecha o pool e esquece o engine, para que o próximo `get_engine` releia as settings."""
    global _engine, _session_factory
    if _engine is not None:
        await _engine.dispose()
    _engine = None
    _session_factory = None
