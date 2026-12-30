"""O que precisa valer igual em SQLite e em Postgres.

Roda sempre em SQLite. Com `TEST_POSTGRES_URL` apontando para um banco **descartável** (todas as
tabelas dele são apagadas a cada teste), roda também em Postgres:

    TEST_POSTGRES_URL=postgresql+asyncpg://postgres:postgres@localhost/test pytest tests/test_database.py

Todos os processos dividiriam o mesmo Postgres, então aqui não se usa `-n`.
"""

import asyncio
import os
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError

from src.config import get_settings
from src.db.models import Base, LimitRequestModel, ScoreEventModel, ScoreLimitModel
from src.db.repositories import (
    ClientAlreadyExists,
    ClientRepository,
    DecisionRepository,
    SandboxRepository,
)
from src.db.schema import upgrade
from src.db.seed import seed_database
from src.db.session import dispose_engine, get_engine, session_scope
from src.db.unit_of_work import CreditUnit, StaleClient
from src.policy.credit_policy import CREDIT_POLICY, ScoreBand
from src.services.decision_service import DecisionService
from src.services.review_service import ReviewService
from src.services.sandbox_service import SandboxService, sandbox_key
from src.utils.exceptions import ReviewAlreadyDecided
from tests.conftest import TEST_CPF
from tests.credit_helpers import answers, count_decisions, make_client, reload

POSTGRES_URL = os.environ.get("TEST_POSTGRES_URL")

clients = ClientRepository()
decisions = DecisionService()
reviews = ReviewService()
sandboxes = SandboxService()


@pytest.fixture(
    autouse=True,
    params=[
        "sqlite",
        pytest.param(
            "postgres",
            marks=pytest.mark.skipif(not POSTGRES_URL, reason="TEST_POSTGRES_URL não definida"),
        ),
    ],
)
async def database(request, monkeypatch):
    """Aponta o app inteiro para o banco da vez, semeado do zero."""
    if request.param == "sqlite":
        yield request.param
        return
    settings = get_settings()
    await dispose_engine()
    monkeypatch.setattr(settings, "database_url", POSTGRES_URL)
    monkeypatch.setattr(settings, "demo_reset_allow_non_sqlite", True)
    await seed_database(reset=True)
    yield request.param
    # Cada teste tem o seu event loop, e uma conexão do asyncpg não muda de loop.
    await dispose_engine()


# ------------------------------------------------------------------------ tipos


@pytest.mark.parametrize("amount", ["0.01", "1234.56", "999999.99", "1000000.00"])
async def test_money_survives_to_the_cent(amount) -> None:
    client = await make_client(limit=amount)
    assert (await reload(client)).limite_atual == Decimal(amount)
    async with session_scope() as session:
        raw = await session.scalar(
            text("SELECT limite_atual FROM clients WHERE cpf = :cpf"), {"cpf": client.cpf}
        )
    assert raw == int(Decimal(amount) * 100)


async def test_instants_come_back_in_utc_with_a_timezone() -> None:
    """O SQLite devolvia sem fuso e o Postgres com, então a trilha mudava de sentido."""
    client = await make_client()
    brasilia = timezone(timedelta(hours=-3))
    moment = datetime(2026, 12, 30, 21, 30, tzinfo=brasilia)
    await sandboxes.create(TEST_CPF, "sessao")
    assert await SandboxRepository().touch(sandbox_key("sessao"), moment)
    async with session_scope() as session:
        stored = await session.scalar(
            text("SELECT sandbox_expires_at FROM clients WHERE sandbox_key IS NOT NULL")
        )
    assert str(stored).startswith("2026-12-31 00:30")

    decision = (await decisions.apply_increase(client.cpf, Decimal(9000))).decision
    listed = (await DecisionRepository().list_by_cpf(client.cpf))[0]
    assert listed == decision
    assert listed.created_at.utcoffset() == timedelta(0)


async def test_naive_instant_is_refused() -> None:
    await sandboxes.create(TEST_CPF, "sessao")
    with pytest.raises(Exception, match="fuso"):
        await SandboxRepository().touch(sandbox_key("sessao"), datetime(2026, 12, 30))


# --------------------------------------------------------- garantias do banco


async def test_schema_matches_the_models() -> None:
    def differences(connection) -> list:
        options = {"compare_type": True}
        return compare_metadata(
            MigrationContext.configure(connection, opts=options), Base.metadata
        )

    async with get_engine().begin() as connection:
        await connection.run_sync(Base.metadata.drop_all)
        await connection.execute(text("DROP TABLE alembic_version"))
        await connection.run_sync(upgrade)
        assert await connection.run_sync(differences) == []


async def test_database_itself_refuses_a_second_open_review() -> None:
    client = await make_client()
    waiting = (await decisions.apply_increase(client.cpf, Decimal(20000))).decision
    with pytest.raises(IntegrityError):
        async with session_scope() as session:
            copy = select(LimitRequestModel).where(
                LimitRequestModel.protocol == waiting.protocol
            )
            row = (await session.scalars(copy)).one()
            values = {
                column.name: getattr(row, column.name)
                for column in LimitRequestModel.__table__.columns
                if column.name != "id"
            }
            session.add(LimitRequestModel(**{**values, "protocol": "BA-2026-ZZZZZZ"}))


async def test_stale_read_cannot_be_written() -> None:
    client = await make_client()
    await decisions.apply_increase(client.cpf, Decimal(9000))
    with pytest.raises(StaleClient):
        async with session_scope() as session:
            await CreditUnit(session).save_client(client, limit=Decimal(1))
    assert (await reload(client)).limite_atual == 9000


async def test_outcome_that_changed_cannot_be_overwritten() -> None:
    client = await make_client()
    waiting = (await decisions.apply_increase(client.cpf, Decimal(20000))).decision
    await reviews.reject(client.cpf, waiting.protocol, "Renda não comprovada")
    approved = replace(waiting, outcome="approved", limit_after=Decimal(20000))
    with pytest.raises(StaleClient):
        async with session_scope() as session:
            await CreditUnit(session).move_decision(waiting, approved)
    assert (await decisions.get_decision(client.cpf, waiting.protocol)).outcome == "denied"


async def test_readers_do_not_wait_for_a_writer(database) -> None:
    """Uma decisão gravando não pode parar quem só consulta o limite."""
    client = await make_client()
    async with session_scope() as writing:
        await CreditUnit(writing).save_client(client, limit=Decimal(9000))
        async with asyncio.timeout(2):
            assert (await reload(client)).limite_atual == 8000
    assert (await reload(client)).limite_atual == 9000
    if database == "sqlite":
        async with session_scope() as session:
            assert await session.scalar(text("PRAGMA journal_mode")) == "wal"


async def test_a_writer_waits_for_its_turn_longer_than_the_sqlite_default(database) -> None:
    """Com quinze visitantes gravando sem parar, os cinco segundos do padrão viravam erro 500."""
    if database != "sqlite":
        pytest.skip("a fila de quem grava é do SQLite")
    async with session_scope() as session:
        assert await session.scalar(text("PRAGMA busy_timeout")) == 20_000
        # 1 = NORMAL. Com o padrão (FULL), cada commit esperava o disco com a trava na mão.
        assert await session.scalar(text("PRAGMA synchronous")) == 1


async def test_duplicate_customer_is_a_named_error() -> None:
    client = await make_client()
    with pytest.raises(ClientAlreadyExists):
        await clients.create(client)


async def test_bands_in_the_database_are_the_policy() -> None:
    async with session_scope() as session:
        rows = await session.scalars(select(ScoreLimitModel).order_by(ScoreLimitModel.score_min))
        stored = tuple(ScoreBand(row.score_min, row.score_max, row.limite) for row in rows)
    assert stored == CREDIT_POLICY.bands


# ---------------------------------------------------------------- concorrência


async def test_races_on_the_real_driver() -> None:
    client = await make_client()
    amounts = [Decimal(15000), Decimal(9000), Decimal(12000)]
    await asyncio.gather(*(decisions.apply_increase(client.cpf, a) for a in amounts))
    assert (await reload(client)).limite_atual == 15000

    keyed = await asyncio.gather(
        *(
            decisions.apply_increase(client.cpf, Decimal(20000), idempotency_key="k")
            for _ in range(6)
        )
    )
    assert len({result.decision.protocol for result in keyed}) == 1
    assert await count_decisions(client.cpf) == 4

    protocol = keyed[0].decision.protocol
    verdicts = await asyncio.gather(
        reviews.approve(client.cpf, protocol, "Aprovado"),
        reviews.reject(client.cpf, protocol, "Recusado"),
        return_exceptions=True,
    )
    assert sum(isinstance(verdict, ReviewAlreadyDecided) for verdict in verdicts) == 1


async def test_interviews_at_the_same_time_count_once() -> None:
    client = await make_client(score=315, limit="500")
    results = await asyncio.gather(
        *(decisions.apply_interview(client.cpf, answers()) for _ in range(4))
    )
    assert sum(result.scored for result in results) == 1


# --------------------------------------------------------------------- cascata


async def test_deleting_a_copy_leaves_no_orphans() -> None:
    copy = await sandboxes.create(TEST_CPF, "sessao")
    await decisions.apply_interview(copy.cpf, answers())
    await decisions.apply_increase(copy.cpf, Decimal(9000))
    assert await sandboxes.delete_by_session("sessao")
    async with session_scope() as session:
        for model in (ScoreEventModel, LimitRequestModel):
            assert await session.scalar(select(func.count()).select_from(model)) == 0


async def test_restart_without_reset_keeps_accounts_and_decisions() -> None:
    client = await make_client()
    await decisions.apply_increase(client.cpf, Decimal(9000))
    await decisions.apply_increase(TEST_CPF, Decimal(9000))
    assert await seed_database() == {"clients": 0, "score_limits": 0}
    assert (await reload(client)).limite_atual == 9000
    # O seed não sobrescreve o cliente que já existe.
    assert (await clients.get_by_cpf(TEST_CPF)).limite_atual == 9000
