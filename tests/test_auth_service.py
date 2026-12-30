"""A conferência de credencial, a mesma no chat e na API, sob palpite e sob concorrência."""

import asyncio
import logging
from datetime import date

import pytest
from httpx import AsyncClient

from src.config import get_settings
from src.db.repositories import ClientRepository
from src.db.seed import seed_database
from src.services.auth_attempts import AuthAttemptTracker, auth_attempt_tracker
from src.services.auth_service import AuthService
from tests.conftest import SECOND_TEST_CPF, TEST_CPF
from tests.credit_helpers import make_client

RIGHT = date(1988, 4, 18)
WRONG = date(1991, 1, 1)
UNKNOWN_CPF = "52998224725"


class CountingRepository(ClientRepository):
    def __init__(self) -> None:
        self.lookups = 0

    async def get_by_cpf(self, cpf):
        self.lookups += 1
        await asyncio.sleep(0.01)
        return await super().get_by_cpf(cpf)


@pytest.fixture
def repository() -> CountingRepository:
    return CountingRepository()


@pytest.fixture
def auth(repository: CountingRepository) -> AuthService:
    return AuthService(client_repository=repository, attempt_tracker=AuthAttemptTracker())


async def say(client: AsyncClient, session_id: str | None, message: str, locale: str = "pt-BR"):
    response = await client.post(
        "/unified/chat",
        json={"session_id": session_id, "message": message},
        headers={"Accept-Language": locale},
    )
    return response.json()


@pytest.fixture
async def cpf() -> str:
    """Um cliente comum. Os do seed de teste são personas, que têm outra regra de bloqueio."""
    return (await make_client()).cpf


# --------------------------------------------------------------------- bloqueio


async def test_right_birthdate_does_not_open_a_locked_cpf(auth, repository, cpf) -> None:
    for _ in range(3):
        assert not (await auth.verify_credentials(cpf, WRONG)).ok
    before = repository.lookups

    check = await auth.verify_credentials(cpf, RIGHT)
    assert (check.status, check.locked, check.client) == ("locked", True, None)
    # Recusado antes de comparar: o banco nem foi consultado.
    assert repository.lookups == before


async def test_parallel_guesses_get_three_tries_in_total(auth, cpf, own_pool) -> None:
    """Trinta requisições juntas passavam todas pela conferência do bloqueio."""
    checks = await asyncio.gather(*(auth.verify_credentials(cpf, WRONG) for _ in range(30)))
    statuses = [check.status for check in checks]
    # Só três datas são comparadas, e nem a certa abre a conta depois delas.
    assert (statuses.count("wrong_birthdate"), statuses.count("locked")) == (3, 27)
    assert (await auth.verify_credentials(cpf, RIGHT)).status == "locked"


async def test_success_gives_the_attempts_back(auth, cpf) -> None:
    await auth.verify_credentials(cpf, WRONG)
    await auth.verify_credentials(cpf, WRONG)
    check = await auth.verify_credentials(cpf, RIGHT)
    assert check.ok and check.client.nome == "Fernanda Teste"
    assert (await auth.verify_credentials(cpf, WRONG)).remaining_attempts == 2


async def test_unknown_cpf_costs_attempts_like_a_known_one(auth, cpf) -> None:
    known = [await auth.verify_credentials(cpf, WRONG) for _ in range(4)]
    unknown = [await auth.verify_credentials(UNKNOWN_CPF, WRONG) for _ in range(4)]
    assert [c.remaining_attempts for c in known] == [c.remaining_attempts for c in unknown]
    assert [c.locked for c in known] == [c.locked for c in unknown] == [False, False, True, True]


async def test_one_visitor_never_locks_a_public_persona_for_the_others(auth) -> None:
    """O CPF e a data da Maria estão na tela inicial: três erros de um trancavam para todos."""
    maria = date(1990, 5, 15)
    for _ in range(3):
        assert not (await auth.verify_credentials(TEST_CPF, WRONG, visitor="ana")).ok
    assert (await auth.verify_credentials(TEST_CPF, maria, visitor="ana")).status == "locked"
    assert not auth.is_locked(TEST_CPF)
    assert (await auth.verify_credentials(TEST_CPF, maria, visitor="bia")).ok
    # Quem não se identifica divide uma contagem só, e ela também não alcança os outros.
    for _ in range(3):
        await auth.verify_credentials(SECOND_TEST_CPF, WRONG)
    assert (await auth.verify_credentials(SECOND_TEST_CPF, date(1985, 3, 22))).locked
    assert (await auth.verify_credentials(SECOND_TEST_CPF, date(1985, 3, 22), visitor="bia")).ok


async def test_customers_of_the_public_list_are_not_locked_for_everybody(
    auth, monkeypatch
) -> None:
    """O README manda ler a lista inteira do seed, e não só as quatro personas."""
    monkeypatch.setattr(get_settings(), "demo_persona_count", 1)
    await seed_database(reset=True)
    for _ in range(3):
        await auth.verify_credentials(TEST_CPF, WRONG, visitor="ana")
    maria = date(1990, 5, 15)
    assert (await auth.verify_credentials(TEST_CPF, maria, visitor="ana")).locked
    check = await auth.verify_credentials(TEST_CPF, maria, visitor="bia")
    assert check.ok and not check.client.is_demo_persona


async def test_changing_visitor_gives_nothing_on_a_real_account(auth, cpf) -> None:
    for number in range(3):
        await auth.verify_credentials(cpf, WRONG, visitor=f"sessao-{number}")
    assert (await auth.verify_credentials(cpf, RIGHT, visitor="sessao-nova")).status == "locked"


async def test_personas_are_ordinary_customers_outside_the_demo(auth, monkeypatch) -> None:
    monkeypatch.setattr(auth._settings, "demo_mode", False)
    for number in range(3):
        await auth.verify_credentials(TEST_CPF, WRONG, visitor=f"sessao-{number}")
    check = await auth.verify_credentials(TEST_CPF, date(1990, 5, 15), visitor="sessao-nova")
    assert check.status == "locked"


async def test_database_failure_does_not_cost_the_customer_an_attempt(
    auth, monkeypatch, cpf
) -> None:
    async def down(_cpf):
        raise ConnectionError("banco fora")

    with monkeypatch.context() as patch:
        patch.setattr(auth._clients, "get_by_cpf", down)
        for _ in range(5):
            with pytest.raises(ConnectionError):
                await auth.verify_credentials(cpf, RIGHT)
    assert (await auth.verify_credentials(cpf, RIGHT)).ok


async def test_garbage_from_one_caller_does_not_lock_garbage_from_another(auth) -> None:
    for _ in range(3):
        await auth.verify_credentials("aaaaaaaaaaa", WRONG)
    assert (await auth.verify_credentials("aaaaaaaaaaa", WRONG)).status == "locked"
    assert (await auth.verify_credentials("bbbbbbbbbbb", WRONG)).status == "invalid_cpf"


def test_asking_never_creates_a_record() -> None:
    """Consultar CPFs ao acaso fazia o dicionário crescer sem limite."""
    tracker = AuthAttemptTracker()
    for number in range(500):
        assert not tracker.is_locked(f"{number:011d}")
        assert tracker.remaining(f"{number:011d}") == 3
    assert tracker._records == {}


def test_expired_records_are_dropped(monkeypatch) -> None:
    from src.services import auth_attempts

    now = 1_000.0
    monkeypatch.setattr(auth_attempts.time, "monotonic", lambda: now)
    tracker = AuthAttemptTracker()
    for number in range(50):
        tracker.register_failure(f"{number:011d}")
    now += 24 * 3600
    tracker.register_failure(TEST_CPF)
    assert list(tracker._records) == [TEST_CPF]


# -------------------------------------------------------------- chat e API juntos


@pytest.mark.parametrize(
    ("locale", "expected"), [("pt-BR", "está bloqueado"), ("en", "is locked")]
)
async def test_chat_refuses_a_cpf_locked_through_the_api(client, cpf, locale, expected) -> None:
    for _ in range(3):
        response = await client.post(
            "/triage/authenticate", json={"cpf": cpf, "birthdate": "1991-01-01"}
        )
        assert response.status_code == 401
    answer = await say(client, None, cpf, locale)
    assert expected in answer["message"]
    answer = await say(client, answer["session_id"], "18/04/1988", locale)
    assert answer["authenticated"] is False


async def test_cpf_locked_while_the_chat_waits_for_the_birthdate(client, cpf) -> None:
    """A sessão aberta antes do bloqueio não pode ser a porta dos fundos."""
    session_id = (await say(client, None, cpf))["session_id"]
    for _ in range(3):
        auth_attempt_tracker.register_failure(cpf)
    answer = await say(client, session_id, "18/04/1988")
    assert answer["authenticated"] is False
    assert "está bloqueado" in answer["message"]


@pytest.mark.parametrize(
    ("locale", "expected"),
    [("pt-BR", "Anotei a sua data de nascimento"), ("en", "date of birth")],
)
async def test_a_birthdate_told_before_the_cpf_is_not_half_a_cpf(client, locale, expected) -> None:
    """Quem repete a data depois do bloqueio lia "Encontrei só 0 dígitos"."""
    session_id = None
    for _ in range(2):
        answer = await say(client, session_id, "01/01/1990", locale)
        session_id = answer["session_id"]
        assert expected in answer["message"]
        assert "11" not in answer["message"]


async def test_new_conversations_do_not_give_new_attempts(client, cpf) -> None:
    for guess in ("01/01/1991", "02/01/1991", "03/01/1991"):
        session_id = (await say(client, None, cpf))["session_id"]
        assert (await say(client, session_id, guess))["authenticated"] is False
    answer = await say(client, None, cpf)
    assert "está bloqueado" in answer["message"]


async def test_persona_locked_in_one_conversation_opens_in_another(client) -> None:
    session_id = (await say(client, None, TEST_CPF))["session_id"]
    for guess in ("01/01/1991", "02/01/1991", "03/01/1991", "15/05/1990"):
        assert (await say(client, session_id, guess))["authenticated"] is False
    session_id = (await say(client, None, TEST_CPF))["session_id"]
    assert (await say(client, session_id, "15/05/1990"))["authenticated"] is True


async def test_wrong_birthdate_leaves_no_customer_data_in_the_log(client, caplog, cpf) -> None:
    with caplog.at_level(logging.DEBUG, logger="src"):
        response = await client.post(
            "/triage/authenticate", json={"cpf": cpf, "birthdate": "1991-01-01"}
        )
        assert response.status_code == 401
    assert cpf not in caplog.text
    assert "1988-04-18" not in caplog.text and "Fernanda" not in caplog.text
