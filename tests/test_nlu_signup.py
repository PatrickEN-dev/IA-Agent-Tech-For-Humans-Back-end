"""Cadastro: quem quer abrir conta, quem já tem, e o que é nome de gente.

"never mind" virava "Prazer, never!" e "My name is John Smith" virava "Conta criada, My!".
"""

import pytest

from src.nlu.fields import without_identity
from src.nlu.signup import (
    extract_cep,
    extract_name,
    field_to_correct,
    is_existing_customer,
    wants_generated_cpf,
    wants_login,
    wants_signup,
    wants_to_skip,
)

NAMES: list[tuple[str, str | None]] = [
    ("meu nome é João Silva", "João Silva"),
    ("My name is John Smith", "John Smith"),
    ("never mind", None),
    ("I want to cancel", None),
    ("quero ver meu limite", None),
    ("1234 5678", None),
    ("😀 😀", None),
    ("joão da silva", "João da Silva"),
    ("ANA LIMA", "Ana Lima"),
    ("me chamo Ana Lima, e você?", "Ana Lima"),
    ("I'm Mary O'Brien", "Mary O'Brien"),
    ("já sou cliente", None),
    ("Ronald McDonald", "Ronald McDonald"),
    ("Maria", "Maria"),
    ("pode me chamar de Ana Lima", "Ana Lima"),
    ("Hi, I'm John Smith", "John Smith"),
    ("sou a Maria Souza", "Maria Souza"),
    ("José", "José"),
    ("Jean-Pierre Martin", "Jean-Pierre Martin"),
    ("cancelar", None),
    ("Sol Nascente", "Sol Nascente"),
]


@pytest.mark.parametrize(("message", "expected"), NAMES)
def test_name(message: str, expected: str | None) -> None:
    assert extract_name(message) == expected


@pytest.mark.parametrize(
    "message",
    [
        "quero criar conta",
        "sign up",
        "create account",
        "I'm new here",
        "I don't have an account",
        "I don't have a CPF",
        "abrir uma conta",
        "não tenho cadastro",
        "quero me cadastrar",
        "open an account please",
        "não sou cliente",
        "sou novo aqui",
        "cadastro",
        "cadastro, por favor",
        "quero fazer cadastro",
    ],
)
def test_wants_an_account(message: str) -> None:
    assert wants_signup(message)


@pytest.mark.parametrize(
    "message",
    [
        "já tenho cadastro, cpf 52998224725",
        "não quero criar conta, já sou cliente",
        "quero atualizar meu cadastro",
        "I already have an account",
        "oi",
        "52998224725",
        "I don't want to create an account",
    ],
)
def test_does_not_want_an_account(message: str) -> None:
    assert not wants_signup(message)


def test_an_existing_customer_says_so_in_both_languages() -> None:
    assert is_existing_customer("já sou cliente")
    assert is_existing_customer("I already have an account")
    assert not is_existing_customer("I don't have an account")


@pytest.mark.parametrize(
    "message",
    [
        "generate one for me",
        "I don't have one",
        "make one up",
        "gera um pra mim",
        "you choose",
        "tanto faz",
        "any",
        "não tenho",
    ],
)
def test_wants_a_generated_cpf(message: str) -> None:
    assert wants_generated_cpf(message)


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("pular", True),
        ("skip", True),
        ("I'd rather not", True),
        ("não quero", True),
        ("01310-100", False),
        ("no thanks", True),
        ("pass", True),
    ],
)
def test_skipping_an_optional_answer(message: str, expected: bool) -> None:
    assert wants_to_skip(message) is expected


# ------------------------------------------------------------------ entradas da revisão


@pytest.mark.parametrize(
    ("text", "name"),
    [
        ("Maria Silva.", "Maria Silva"),
        ("J. R. Tolkien", "J. R. Tolkien"),
        ("Sammy Davis Jr.", "Sammy Davis Jr."),
        ("van der Berg", "Van der Berg"),
        ("Anna van der Berg", "Anna van der Berg"),
    ],
)
def test_the_name_keeps_only_the_dots_that_belong_to_it(text: str, name: str) -> None:
    assert extract_name(text) == name


def test_giving_the_cep_is_not_skipping_it() -> None:
    assert not wants_to_skip("não, meu cep é 01310-100")
    assert wants_to_skip("não tenho")


def test_refusing_a_generated_cpf() -> None:
    assert not wants_generated_cpf("don't generate one")
    assert not wants_generated_cpf("não gera")
    assert wants_generated_cpf("não tenho, gera um")


@pytest.mark.parametrize(
    ("message", "field"),
    [
        ("errei minha data, é 11/10/1990", "birthdate"),
        ("a data tá errada", "birthdate"),
        ("I got my birthday wrong", "birthdate"),
        ("errei o cpf", "cpf"),
        ("esse não é meu cpf", "cpf"),
        ("I typed the wrong CPF", "cpf"),
        ("quero corrigir meu nome", "name"),
        ("I want to change my name", "name"),
        ("the postal code is wrong", "cep"),
        ("my name is correct", None),
        ("João Silva", None),
        ("11/10/1990", None),
        ("quero mudar meu limite", None),
    ],
)
def test_the_field_that_is_wrong(message: str, field: str | None) -> None:
    assert field_to_correct(message) == field


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("entrar", True), ("sim, é minha", True), ("log in", True), ("it's mine", True),
        ("sign in please", True), ("sign up", False), ("minha data é 11/10/1990", False),
    ],
)  # fmt: skip
def test_prefers_the_existing_account(message: str, expected: bool) -> None:
    assert wants_login(message) is expected


@pytest.mark.parametrize(
    ("message", "cep"),
    [
        ("01310-100", "01310100"), ("meu cep é 01310 100", "01310100"), ("01.310-100", "01310100"),
        ("1310100", None), ("529.982.247-25", None), ("52998224725", None), ("15/05/1990", None),
    ],
)  # fmt: skip
def test_postal_code(message: str, cep: str | None) -> None:
    assert extract_cep(message) == cep


def test_the_request_is_kept_without_the_credential() -> None:
    assert without_identity("quero 12 mil, cpf 526.859.556-31, nasci em 15 de maio de 1990") == (
        "quero 12 mil, cpf , nasci em"
    )
    assert without_identity("João Silva") == "João Silva"
