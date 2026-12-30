"""Cadastro: corridas pelo mesmo CPF e respostas recusadas na hora em que são dadas."""

import asyncio
import logging
from datetime import UTC, date, datetime

import pytest
from httpx import AsyncClient

from src.db.repositories import ClientRepository
from src.i18n import use_locale
from src.services import signup_service
from src.services.signup_service import SignupError, SignupService
from src.utils.cpf import is_valid_cpf, random_valid_cpf
from src.utils.person_name import parse_person_name
from tests.conftest import TEST_CPF
from tests.credit_helpers import travel_to

BODY = {"nome": "Ana Souza", "data_nascimento": "1990-01-01"}


# --------------------------------------------------------------------- corridas


async def test_same_cpf_at_the_same_time_creates_one_account(client: AsyncClient) -> None:
    """Dez cadastros juntos: um 201 e nove respostas de erro 500, com SQL no log."""
    body = {**BODY, "cpf": random_valid_cpf()}
    responses = await asyncio.gather(*(client.post("/signup", json=body) for _ in range(10)))
    codes = sorted(response.status_code for response in responses)
    assert codes[0] == 201
    assert set(codes[1:]) == {409}


async def test_signups_without_cpf_never_collide(client: AsyncClient) -> None:
    responses = await asyncio.gather(*(client.post("/signup", json=BODY) for _ in range(10)))
    assert {response.status_code for response in responses} == {201}
    assert len({response.json()["cpf"] for response in responses}) == 10


async def test_drawn_cpf_that_lost_the_race_is_drawn_again(monkeypatch) -> None:
    """A checagem diz que o CPF está livre e a gravação discorda: o cliente nem fica sabendo."""
    free = random_valid_cpf()
    draws = iter([TEST_CPF, free])
    monkeypatch.setattr(signup_service, "random_valid_cpf", lambda: next(draws))

    class SeesNobody(ClientRepository):
        async def exists(self, cpf: str) -> bool:
            return False

    service = SignupService(client_repository=SeesNobody())
    result = await service.register(nome="Ana Souza", cpf=None, data_nascimento=date(1990, 1, 1))
    assert result.client.cpf == free


async def test_lost_race_tells_the_customer_and_logs_nothing_personal(caplog) -> None:
    class SeesNobody(ClientRepository):
        async def exists(self, cpf: str) -> bool:
            return False

    service = SignupService(client_repository=SeesNobody())
    # Os drivers ficam em WARNING por `setup_logging`; o que sobra para vazar é o nosso log e o
    # texto da exceção do SQLAlchemy.
    with caplog.at_level(logging.DEBUG, logger="src"), pytest.raises(SignupError) as error:
        await service.register(
            nome="Zuleica Teste", cpf=TEST_CPF, data_nascimento=date(1979, 12, 25)
        )
    assert error.value.code == "cpf_taken"
    text = caplog.text + repr(error.value.__cause__) + repr(error.value.__cause__.__cause__)
    for secret in (TEST_CPF, "Zuleica", "1979-12-25"):
        assert secret not in text


@pytest.mark.parametrize("written", ["١٢٣٤٥٦٧٨٩٠٩", "１２３４５６７８９０９", "१२३४५६७८९०९"])
async def test_same_cpf_in_other_digits_is_not_a_second_account(written) -> None:
    """Para o Python isto são dígitos, e a conta dos verificadores fecha."""
    assert not is_valid_cpf(written)
    with pytest.raises(SignupError) as error:
        await SignupService().register(
            nome="Ana Souza", cpf=written, data_nascimento=date(1990, 1, 1)
        )
    assert error.value.code == "cpf_invalid"


def test_suggested_cpfs_do_not_come_from_a_seedable_generator() -> None:
    """Com `random`, quem fixasse a semente previa o CPF do próximo visitante."""
    import random

    random.seed(7)
    first = random_valid_cpf()
    random.seed(7)
    assert first != random_valid_cpf()
    assert is_valid_cpf(first)


# ------------------------------------------------------------------------ idade


@pytest.mark.parametrize(
    ("birthdate", "code"),
    [
        (date(2008, 12, 30), None),
        (date(2008, 12, 31), "underage"),
        (date(2026, 12, 31), "birthdate_future"),
        (date(1890, 1, 1), "birthdate_implausible"),
    ],
)
def test_age_is_counted_on_the_brazilian_calendar(monkeypatch, birthdate, code) -> None:
    # 31/12 à 1h em UTC ainda é dia 30 em Brasília.
    travel_to(monkeypatch, datetime(2026, 12, 31, 1, tzinfo=UTC))
    service = SignupService()
    if code is None:
        assert service.validate_birthdate(birthdate) == birthdate
        return
    with pytest.raises(SignupError) as error:
        service.validate_birthdate(birthdate)
    assert error.value.code == code


# ------------------------------------------------------------------------- nome


@pytest.mark.parametrize(
    ("written", "stored"),
    [
        ("Meu nome é João Silva", "João Silva"),
        ("meu nome e joao silva", "Joao Silva"),
        ("My name is John Smith", "John Smith"),
        ("I'm john smith", "John Smith"),
        ("Oi, me chamo Ana Lúcia.", "Ana Lúcia"),
        ("sou a Beatriz Costa", "Beatriz Costa"),
        ("Nome: MARIA DA SILVA", "Maria da Silva"),
        ("Seu Jorge", "Seu Jorge"),
        ("Conor O'Brien", "Conor O'Brien"),
        ("jean-luc picard", "Jean-Luc Picard"),
        ("Ronald McDonald", "Ronald McDonald"),
        ("Martin Luther King Jr.", "Martin Luther King Jr."),
        ("José d'Ávila", "José d'Ávila"),
        # Outros jeitos de se apresentar viravam parte do nome: "This Is John Smith".
        ("this is John Smith", "John Smith"),
        ("It's John Smith", "John Smith"),
        ("My name is: John Smith", "John Smith"),
        ("é João da Silva", "João da Silva"),
        ("Meu nome é: João Silva", "João Silva"),
        ("aqui é o João Silva", "João Silva"),
        ("Aqui quem fala é a Ana Lima", "Ana Lima"),
        ("Hi! I'm Mary Ann", "Mary Ann"),
        # Nomes curtos ou que também são palavras.
        ("Ng Wei", "Ng Wei"),
        ("Sim Wong", "Sim Wong"),
        ("Will Smith", "Will Smith"),
        ("Nguyễn Văn An", "Nguyễn Văn An"),
    ],
)
def test_name_is_what_the_person_is_called(written, stored) -> None:
    assert SignupService.validate_name(written) == stored


@pytest.mark.parametrize(
    ("written", "code"),
    [
        ("quero aumentar meu limite", "name_invalid"),
        ("I want a credit limit increase", "name_invalid"),
        ("1234 5678", "name_invalid"),
        ("Ana 123", "name_invalid"),
        ("<script>alert(1)</script> x", "name_invalid"),
        ("Ana\u202eevil Souza", "name_invalid"),
        ("Ana https://golpe.example", "name_invalid"),
        # Conversa no lugar do nome: o banco passava a chamar o cliente de "Bom".
        ("bom dia", "name_invalid"),
        ("Boa tarde!", "name_invalid"),
        ("good morning.", "name_invalid"),
        ("tanto faz", "name_invalid"),
        ("sei lá", "name_invalid"),
        ("I don't know", "name_invalid"),
        ("I don’t know", "name_invalid"),
        ("who are you?", "name_invalid"),
        ("João Silva e você", "name_invalid"),
        ("abrir poupança", "name_invalid"),
        ("open savings", "name_invalid"),
        ("Ana", "name_incomplete"),
        ("My name is John", "name_incomplete"),
        ("Jo", "name_too_short"),
        ("Ana " + "b" * 200, "name_too_long"),
    ],
)
def test_what_is_not_a_name_is_refused(written, code) -> None:
    for locale in ("pt-BR", "en"):
        with use_locale(locale), pytest.raises(SignupError) as error:
            SignupService.validate_name(written)
        assert error.value.code == code
        assert error.value.message and "{" not in error.value.message


def test_word_without_letters_is_not_a_name() -> None:
    assert parse_person_name("-- ''") is None
    assert parse_person_name("") is None


async def test_chat_refuses_a_minor_before_asking_anything_else(client: AsyncClient) -> None:
    """A idade só era vista no fim: CPF, e-mail e CEP iam para o lixo junto."""

    async def say(session_id: str | None, message: str) -> dict:
        payload = {"session_id": session_id, "message": message}
        return (await client.post("/unified/chat", json=payload)).json()

    session_id = (await say(None, "quero criar uma conta"))["session_id"]
    await say(session_id, "Pedro Alves")
    answer = await say(session_id, "01/01/2015")
    assert "18" in answer["message"]
    # Continua na mesma pergunta: corrigir a data segue o cadastro.
    answer = await say(session_id, "01/01/1995")
    assert "cpf" in answer["message"].lower()
    # E o CPF que já tem conta é recusado aqui, não depois do CEP.
    answer = await say(session_id, TEST_CPF)
    with use_locale("pt-BR"):
        assert answer["message"] == SignupError("cpf_taken").message
