"""Cadastro: quem quer abrir conta, quem já tem, e o que é nome de gente.

"never mind" virava "Prazer, never!" e "My name is John Smith" virava "Conta criada, My!".
"""

import pytest

from src.nlu.signup import (
    extract_name,
    is_existing_customer,
    wants_generated_cpf,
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
