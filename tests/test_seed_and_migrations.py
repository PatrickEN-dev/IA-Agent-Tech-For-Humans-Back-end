"""O boot: um dado inicial ruim não apaga o banco, e o esquema só muda por migração."""

import io
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from alembic import command
from sqlalchemy import create_engine, inspect, text

from src.config import get_settings
from src.db.repositories import ClientRepository
from src.db.schema import UnversionedDatabase, alembic_config, recreate, upgrade
from src.db.seed import SeedError, seed_database
from src.db.session import dispose_engine
from src.models.money import MAX_MONEY, as_money, from_cents, round_money, to_cents
from src.utils import clock
from tests.conftest import CLIENTS_CSV, SCORE_LIMITS_CSV, TEST_CPF
from tests.credit_helpers import make_client, reload

clients = ClientRepository()


@pytest.fixture
def seed_files(tmp_path, monkeypatch):
    """Uma pasta de seed só deste teste, para poder estragar."""
    (tmp_path / "clientes.csv").write_text(CLIENTS_CSV, encoding="utf-8")
    (tmp_path / "score_limite.csv").write_text(SCORE_LIMITS_CSV, encoding="utf-8")
    monkeypatch.setattr(get_settings(), "data_dir", tmp_path)
    return tmp_path


# ------------------------------------------------------------------------ seed


async def test_base_score_starts_as_the_score() -> None:
    maria = await clients.get_by_cpf(TEST_CPF)
    assert (maria.score, maria.base_score, maria.version) == (750, 750, 0)


@pytest.mark.parametrize("name", ["clientes.csv", "score_limite.csv"])
async def test_missing_csv_keeps_the_old_database(seed_files, name) -> None:
    """O reset derrubava as tabelas antes de ler o CSV, e o /health seguia dizendo que sim."""
    client = await make_client()
    (seed_files / name).unlink()
    with pytest.raises(SeedError, match="ausente"):
        await seed_database(reset=True)
    assert (await reload(client)).nome == client.nome
    assert await clients.get_by_cpf(TEST_CPF) is not None


@pytest.mark.parametrize(
    ("name", "content", "message"),
    [
        ("clientes.csv", CLIENTS_CSV.splitlines()[0] + "\n", "vazio"),
        ("clientes.csv", CLIENTS_CSV.replace("12345678909", "12345678900"), "CPF invalido"),
        ("score_limite.csv", SCORE_LIMITS_CSV.replace("15000.00", "16000.00"), "diverge"),
        ("score_limite.csv", SCORE_LIMITS_CSV.replace("900,1000", "900,999"), "diverge"),
    ],
)
async def test_bad_csv_stops_the_boot(seed_files, name, content, message) -> None:
    (seed_files / name).write_text(content, encoding="utf-8")
    with pytest.raises(SeedError, match=message):
        await seed_database(reset=True)
    assert await clients.get_by_cpf(TEST_CPF) is not None


async def test_limit_in_the_csv_never_starts_above_the_ceiling(seed_files) -> None:
    """A base original trazia score 315 com R$ 15.000, que a própria política recusaria."""
    header = CLIENTS_CSV.splitlines()[0]
    rows = ["12345678909,Maria Silva,1990-05-15,315,15000.00", "98765432100,Ana Lima,1985-03-22,315,"]
    (seed_files / "clientes.csv").write_text("\n".join([header, *rows]), encoding="utf-8")
    await seed_database(reset=True)
    for cpf in (TEST_CPF, "98765432100"):
        assert (await clients.get_by_cpf(cpf)).limite_atual == 1000


async def test_failure_in_the_middle_of_the_reset_rolls_everything_back(seed_files) -> None:
    client = await make_client()
    duplicated = CLIENTS_CSV + CLIENTS_CSV.splitlines()[1] + "\n"
    (seed_files / "clientes.csv").write_text(duplicated, encoding="utf-8")
    with pytest.raises(Exception, match="UNIQUE|unique"):
        await seed_database(reset=True)
    assert await clients.get_by_cpf(client.cpf) is not None


async def test_reset_is_refused_outside_sqlite(monkeypatch) -> None:
    """Uma variável de ambiente esquecida apagaria o Postgres de produção no primeiro boot."""
    await dispose_engine()
    unreachable = "postgresql+asyncpg://ninguem@localhost:1/producao"
    monkeypatch.setattr(get_settings(), "database_url", unreachable)
    with pytest.raises(SeedError, match="DEMO_RESET_ALLOW_NON_SQLITE"):
        await seed_database(reset=True)
    await dispose_engine()


def test_reset_is_not_the_default() -> None:
    assert type(get_settings()).model_fields["demo_reset_on_start"].default is False


# ------------------------------------------------------------------- migrações


@pytest.fixture
def connection(tmp_path):
    engine = create_engine(f"sqlite:///{(tmp_path / 'migracao.db').as_posix()}")
    with engine.begin() as opened:
        yield opened
    engine.dispose()


def _tables(connection) -> set[str]:
    return set(inspect(connection).get_table_names())


def test_upgrade_and_downgrade(connection) -> None:
    upgrade(connection)
    assert {"clients", "score_events", "limit_requests", "score_limits", "support_cases"} <= _tables(connection)
    indexes = {index["name"]: index for index in inspect(connection).get_indexes("limit_requests")}
    assert indexes["uq_limit_requests_open_review"]["unique"]
    # Rodar de novo, como em todo boot, não faz nada.
    upgrade(connection)
    command.downgrade(alembic_config(connection), "base")
    assert _tables(connection) == {"alembic_version"}


def test_recreated_database_accepts_the_next_migration(connection) -> None:
    recreate(connection)
    assert connection.scalar(text("SELECT version_num FROM alembic_version")) == "0005"
    upgrade(connection)


def test_the_country_arrives_without_losing_what_was_decided(connection) -> None:
    """Recriar a tabela das entrevistas soltaria cada decisão da entrevista que a explica."""
    connection.execute(text("PRAGMA foreign_keys=ON"))
    config = alembic_config(connection)
    command.upgrade(config, "0004")
    now = "'2026-12-01 12:00:00'"
    connection.execute(text(
        "INSERT INTO clients (cpf, nome, data_nascimento, score, base_score, limite_atual, version,"
        " origem, is_demo_persona, criado_em, atualizado_em) VALUES"
        f" ('12345678909', 'Maria', '1990-05-15', 700, 650, 500000, 1, 'seed', 0, {now}, {now})"
    ))  # fmt: skip
    connection.execute(text(
        "INSERT INTO score_events (id, cpf_cliente, score_anterior, score_novo, origem, criado_em,"
        " declared_income, declared_expenses, employment_type, dependents, has_debts,"
        " interview_score, scored, flags) VALUES"
        f" (7, '12345678909', 650, 700, 'entrevista', {now}, 1, 1, 'CLT', 2, 0, 800, 1, '[]')"
    ))  # fmt: skip
    connection.execute(text(
        "INSERT INTO limit_requests (protocol, cpf_cliente, kind, data_hora_solicitacao, limite_atual,"
        " limit_after, status_pedido, policy_version, rule_id, reason_codes, ceiling, score_before,"
        " score_after, base_score, score_event_id, declaration_flags, origin, decided_by) VALUES"
        f" ('BA-1', '12345678909', 'interview', {now}, 1, 1, 'approved', '2027.1', 'R', '[]', 1, 650,"
        " 700, 650, 7, '[]', 'chat', 'policy')"
    ))  # fmt: skip

    command.upgrade(config, "head")
    stored = "SELECT c.country, e.dependents, r.score_event_id FROM clients c, score_events e, limit_requests r"
    assert connection.execute(text(stored)).all() == [("BR", 2, 7)]
    connection.execute(text("UPDATE score_events SET dependents = NULL"))

    # Voltar tira o país e a entrevista que a versão anterior não sabe ler. A conta brasileira fica.
    command.downgrade(config, "0004")
    columns = {column["name"] for column in inspect(connection).get_columns("clients")}
    assert "country" not in columns
    assert connection.execute(text("SELECT cpf FROM clients")).all() == [("12345678909",)]


def test_database_older_than_the_migrations_is_not_guessed(connection) -> None:
    connection.execute(text("CREATE TABLE clients (cpf VARCHAR PRIMARY KEY)"))
    with pytest.raises(UnversionedDatabase, match="--reset"):
        upgrade(connection)


def test_postgres_sql_can_be_generated(monkeypatch) -> None:
    """Sem um Postgres por perto, ao menos o SQL dele precisa sair, com o índice parcial."""
    monkeypatch.setattr(get_settings(), "database_url", "postgresql+asyncpg://localhost/banco")
    config = alembic_config()
    config.output_buffer = io.StringIO()
    command.upgrade(config, "head", sql=True)
    sql = " ".join(config.output_buffer.getvalue().split())
    assert "limite_atual BIGINT NOT NULL" in sql
    assert "TIMESTAMP WITH TIME ZONE" in sql
    assert "ON limit_requests (cpf_cliente) WHERE status_pedido = 'pending_review'" in sql


# ------------------------------------------------------------- dinheiro e hora


@pytest.mark.parametrize("bad", ["0.001", "Infinity", "NaN", "14999.999999", "-Infinity"])
def test_money_is_never_silently_rounded(bad) -> None:
    with pytest.raises(ValueError):
        as_money(Decimal(bad))


def test_money_conversions() -> None:
    assert to_cents(Decimal("8000.5")) == 800050
    assert from_cents(800050) == Decimal("8000.50")
    assert round_money(0.1 + 0.2) == Decimal("0.30")
    # O float 1.005 é menor que 1,005: arredondar pelo texto evita o centavo perdido.
    assert round_money(1.005) == Decimal("1.01")
    assert to_cents(MAX_MONEY) == 100_000_000


def test_today_in_brasilia_is_not_the_server_day(monkeypatch) -> None:
    """Depois das 21h em Brasília o servidor já está no dia seguinte."""
    monkeypatch.setattr(clock, "now_utc", lambda: datetime(2027, 1, 1, 0, 30, tzinfo=UTC))
    assert clock.today_here() == date(2026, 12, 31)
    monkeypatch.setattr(clock, "now_utc", lambda: datetime(2027, 1, 1, 3, 0, tzinfo=UTC))
    assert clock.today_here() == date(2027, 1, 1)
