"""Os clientes americanos da demonstração: o arquivo, a lista da primeira tela e a cópia de cada visitante."""

import csv
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import func, select

from src.config import get_settings
from src.country import policy_for
from src.db.models import ScoreEventModel
from src.db.repositories import ClientRepository
from src.db.seed import US_CLIENTS_CSV, SeedError, seed_database
from src.db.session import session_scope
from src.services.decision_service import DecisionService
from src.services.sandbox_service import SandboxService
from tests.conftest import CLIENTS_CSV, SCORE_LIMITS_CSV, TEST_CPF, ChatClient
from tests.credit_helpers import travel_to
from tests.us_customers import DENISE, GRACE, HELEN, INTERVIEW_AGE, LUIS, US_CUSTOMERS

US_CSV = (Path(__file__).parents[1] / "src" / "data" / US_CLIENTS_CSV).read_text(encoding="utf-8")
NOW = datetime(2026, 12, 30, 15, tzinfo=UTC)

clients = ClientRepository()
sandboxes = SandboxService()


@pytest.fixture
def seed_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Os brasileiros dos testes e os americanos de verdade."""
    (tmp_path / "clientes.csv").write_text(CLIENTS_CSV, encoding="utf-8")
    (tmp_path / "score_limite.csv").write_text(SCORE_LIMITS_CSV, encoding="utf-8")
    (tmp_path / US_CLIENTS_CSV).write_text(US_CSV, encoding="utf-8")
    monkeypatch.setattr(get_settings(), "data_dir", tmp_path)
    return tmp_path


@pytest.fixture
async def seeded(seed_files: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    travel_to(monkeypatch, NOW)
    await seed_database(reset=True)


async def _interviews() -> int:
    async with session_scope() as session:
        return int(await session.scalar(select(func.count()).select_from(ScoreEventModel)) or 0)


# -------------------------------------------------------------------- o arquivo


def test_the_file_has_the_customers_the_tests_use() -> None:
    """`us_customers.py` existe para testar sem o seed. Os dois não podem contar histórias diferentes."""
    found = [
        (
            row["cpf"], row["nome"], row["data_nascimento"], int(row["score"]), int(row["base_score"]),
            Decimal(row["limite_atual"]), Decimal(row["renda_mensal"]), Decimal(row["despesas"]),
            row["tipo_emprego"], row["tem_dividas"] == "true",
        )
        for row in csv.DictReader(US_CSV.splitlines())
    ]  # fmt: skip
    assert found == [
        (
            each.client.cpf, each.client.nome, each.client.data_nascimento, each.client.score,
            each.client.base_score, each.client.limite_atual, each.profile.renda_mensal,
            each.profile.despesas, each.profile.tipo_emprego, each.profile.tem_dividas,
        )
        for each in US_CUSTOMERS
    ]  # fmt: skip


def test_every_birth_date_reads_the_same_in_both_orders() -> None:
    assert all(int(each.client.data_nascimento[-2:]) > 12 for each in US_CUSTOMERS)


async def test_each_customer_starts_with_the_interview_that_explains_the_score(
    seeded: None,
) -> None:
    for customer in US_CUSTOMERS:
        client = await clients.get_by_cpf(customer.client.cpf)
        assert client is not None and client.country == "US"
        assert (client.score, client.base_score) == (
            customer.client.score,
            customer.client.base_score,
        )
        assert client.limite_atual == customer.client.limite_atual
        [declared] = await clients.list_score_events(client.cpf)
        assert (declared.profile, declared.scored) == (customer.profile, True)
        assert (declared.score_anterior, declared.score_novo) == (client.base_score, client.score)
        assert declared.criado_em == NOW - INTERVIEW_AGE
    assert INTERVIEW_AGE > policy_for("US").interview_cooldown


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ("Walker,1991-06-23,316", "Walker,1991-06-23,317", "Denise Walker"),
        ("PART_TIME", "CLT", "Luis Ortega"),
        ("AG31607427", "AG31607428", "Customer ID invalido"),
        ("AG31607427", "AG48271936", "Customer ID invalido"),  # o exemplo das perguntas
        ("AG31607427", "52998224725", "Customer ID invalido"),
    ],
)
async def test_a_file_that_does_not_add_up_stops_the_boot(seed_files, old, new, message) -> None:
    assert old in US_CSV
    (seed_files / US_CLIENTS_CSV).write_text(US_CSV.replace(old, new), encoding="utf-8")
    with pytest.raises(SeedError, match=message):
        await seed_database(reset=True)
    assert await clients.get_by_cpf(TEST_CPF) is not None


async def test_a_data_folder_from_before_still_starts_with_the_brazilians(seed_files) -> None:
    (seed_files / US_CLIENTS_CSV).unlink()
    assert (await seed_database(reset=True))["clients"] == 2
    assert await clients.list_demo_personas("US") == []


async def test_starting_again_adds_nothing(seeded: None) -> None:
    assert (await seed_database())["clients"] == 0
    assert await _interviews() == len(US_CUSTOMERS)


# -------------------------------------------------------------- a primeira tela


async def test_the_list_is_of_one_country(client: ChatClient, monkeypatch) -> None:
    monkeypatch.setattr(get_settings(), "data_dir", Path(__file__).parents[1] / "src" / "data")
    await seed_database(reset=True)

    async def shown(**asked: str) -> list[tuple[str, str, str]]:
        found = (await client.get("/demo/personas", params=asked)).json()["personas"]
        return [(each["primeiro_nome"], each["goal_code"], each["currency"]) for each in found]

    brazilians = [
        ("Maria", "denied", "BRL"), ("Camila", "approved", "BRL"),
        ("Fernanda", "review", "BRL"), ("Patricia", "at_ceiling", "BRL"),
    ]  # fmt: skip
    assert await shown() == await shown(country="BR") == brazilians
    assert await shown(country="US") == [
        ("Denise", "denied", "USD"), ("Luis", "approved", "USD"),
        ("Grace", "review", "USD"), ("Helen", "at_ceiling", "USD"),
    ]  # fmt: skip
    assert (await client.get("/demo/personas", params={"country": "FR"})).status_code == 422


@pytest.mark.parametrize(("locale", "ceiling"), [("en", "$500.00"), ("pt-BR", "US$ 500,00")])
async def test_an_american_card_is_in_dollars(client: ChatClient, seeded, locale, ceiling) -> None:
    asked = {"params": {"country": "US"}, "headers": {"Accept-Language": locale}}
    body = (await client.get("/demo/personas", **asked)).json()
    denise = body["personas"][0]
    assert ceiling in denise["perfil"] and "R$" not in denise["perfil"]
    assert denise["document_formatted"] == "AG-3160-7427"
    assert "Social Security" in body["aviso"] and "CPF" not in body["aviso"]


# -------------------------------------------------------- a cópia do visitante


async def test_the_copy_has_the_interview_and_the_reset_brings_it_back(seeded: None) -> None:
    copy = await sandboxes.create(DENISE.client.cpf, "sessao")
    assert copy.cpf.startswith("AG") and copy.cpf != DENISE.client.cpf
    [declared] = await clients.list_score_events(copy.cpf)
    assert declared.profile == DENISE.profile

    # É dela que saem os fatores de uma recusa.
    decisions = DecisionService()
    denied = (await decisions.apply_increase(copy.cpf, Decimal(5000))).decision
    assert denied.declaration is not None and denied.declaration.profile == DENISE.profile

    # Uma entrevista nova já conta: a do seed é mais velha que o intervalo.
    assert (await decisions.apply_interview(copy.cpf, LUIS.profile)).scored
    fresh = await sandboxes.reset("sessao")
    [again] = await clients.list_score_events(fresh.cpf)
    assert again.profile == DENISE.profile
    assert fresh.score == DENISE.client.score


async def test_a_copy_changes_nothing_in_the_customer_or_in_another_copy(seeded: None) -> None:
    one, other = [await sandboxes.create(GRACE.client.cpf, name) for name in ("ana", "bia")]
    await DecisionService().apply_interview(one.cpf, HELEN.profile)
    for cpf in (GRACE.client.cpf, other.cpf):
        [declared] = await clients.list_score_events(cpf)
        assert declared.profile == GRACE.profile
    await sandboxes.delete_by_session("ana")
    await sandboxes.delete_by_session("bia")
    assert await _interviews() == len(US_CUSTOMERS)


async def test_a_brazilian_copy_still_starts_without_an_interview(seeded: None) -> None:
    copy = await sandboxes.create(TEST_CPF, "sessao")
    assert await clients.list_score_events(copy.cpf) == []
