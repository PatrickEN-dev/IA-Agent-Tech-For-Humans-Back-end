"""A conferência de credencial, a mesma no chat e na API, sob palpite e sob concorrência."""

import asyncio
import logging
from datetime import date

import pytest
from httpx import AsyncClient

from src.db.repositories import ClientRepository
from src.services.auth_attempts import AuthAttemptTracker, auth_attempt_tracker
from src.services.auth_service import AuthService
from tests.conftest import TEST_CPF

RIGHT = date(1990, 5, 15)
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


# --------------------------------------------------------------------- bloqueio


async def test_right_birthdate_does_not_open_a_locked_cpf(auth, repository) -> None:
    for _ in range(3):
        assert not (await auth.verify_credentials(TEST_CPF, WRONG)).ok
    before = repository.lookups

    check = await auth.verify_credentials(TEST_CPF, RIGHT)
    assert (check.status, check.locked, check.client) == ("locked", True, None)
    # Recusado antes de comparar: o banco nem foi consultado.
    assert repository.lookups == before


async def test_parallel_guesses_get_three_tries_in_total(auth, repository) -> None:
    """Trinta requisições juntas passavam todas pela conferência do bloqueio."""
    checks = await asyncio.gather(*(auth.verify_credentials(TEST_CPF, WRONG) for _ in range(30)))
    assert repository.lookups == 3
    assert [check.status for check in checks].count("wrong_birthdate") == 3
    assert auth.is_locked(TEST_CPF)


async def test_success_gives_the_attempts_back(auth) -> None:
    await auth.verify_credentials(TEST_CPF, WRONG)
    await auth.verify_credentials(TEST_CPF, WRONG)
    check = await auth.verify_credentials(TEST_CPF, RIGHT)
    assert check.ok and check.client.nome == "Maria Silva"
    assert (await auth.verify_credentials(TEST_CPF, WRONG)).remaining_attempts == 2


async def test_unknown_cpf_costs_attempts_like_a_known_one(auth, repository) -> None:
    known = [await auth.verify_credentials(TEST_CPF, WRONG) for _ in range(4)]
    unknown = [await auth.verify_credentials(UNKNOWN_CPF, WRONG) for _ in range(4)]
    assert [c.remaining_attempts for c in known] == [c.remaining_attempts for c in unknown]
    assert [c.locked for c in known] == [c.locked for c in unknown] == [False, False, True, True]


async def test_database_failure_does_not_cost_the_customer_an_attempt(auth, monkeypatch) -> None:
    async def down(_cpf):
        raise ConnectionError("banco fora")

    with monkeypatch.context() as patch:
        patch.setattr(auth._clients, "get_by_cpf", down)
        for _ in range(5):
            with pytest.raises(ConnectionError):
                await auth.verify_credentials(TEST_CPF, RIGHT)
    assert (await auth.verify_credentials(TEST_CPF, RIGHT)).ok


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
async def test_chat_refuses_a_cpf_locked_through_the_api(client, locale, expected) -> None:
    for _ in range(3):
        response = await client.post(
            "/triage/authenticate", json={"cpf": TEST_CPF, "birthdate": "1991-01-01"}
        )
        assert response.status_code == 401
    answer = await say(client, None, TEST_CPF, locale)
    assert expected in answer["message"]
    answer = await say(client, answer["session_id"], "15/05/1990", locale)
    assert answer["authenticated"] is False


async def test_cpf_locked_while_the_chat_waits_for_the_birthdate(client) -> None:
    """A sessão aberta antes do bloqueio não pode ser a porta dos fundos."""
    session_id = (await say(client, None, TEST_CPF))["session_id"]
    for _ in range(3):
        auth_attempt_tracker.register_failure(TEST_CPF)
    answer = await say(client, session_id, "15/05/1990")
    assert answer["authenticated"] is False
    assert "está bloqueado" in answer["message"]


async def test_new_conversations_do_not_give_new_attempts(client) -> None:
    for guess in ("01/01/1991", "02/01/1991", "03/01/1991"):
        session_id = (await say(client, None, TEST_CPF))["session_id"]
        assert (await say(client, session_id, guess))["authenticated"] is False
    answer = await say(client, None, TEST_CPF)
    assert "está bloqueado" in answer["message"]


async def test_wrong_birthdate_leaves_no_customer_data_in_the_log(client, caplog) -> None:
    with caplog.at_level(logging.DEBUG, logger="src"):
        response = await client.post(
            "/triage/authenticate", json={"cpf": TEST_CPF, "birthdate": "1991-01-01"}
        )
        assert response.status_code == 401
    assert TEST_CPF not in caplog.text
    assert "1990-05-15" not in caplog.text and "Maria" not in caplog.text
