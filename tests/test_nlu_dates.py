"""Datas nos dois idiomas. A data de nascimento é fator de login: não pode mudar de sentido."""

from datetime import date

import pytest
from hypothesis import given
from hypothesis import strategies as st

from src.nlu.dates import extract_date, find_dates

BIRTHDATE = date(1990, 5, 15)


@pytest.mark.parametrize(
    "text",
    [
        "15/05/1990",
        "15/5/1990",
        "15-05-1990",
        "15.05.1990",
        "15 05 1990",
        "15051990",
        "15/05/90",
        "1990-05-15",
        "1990/05/15",
        "05/15/1990",
        "5/15/1990",
        "May 15, 1990",
        "may 15 1990",
        "15 May 1990",
        "15th of May, 1990",
        "15-May-1990",
        "May the 15th, 1990",
        "15 de maio de 1990",
        "15 de maio, 1990",
        "15 maio 1990",
        "15/mai/1990",
        "nasci em 15 05 1990",
        "I was born on May 15, 1990",
        "nasci em 15/05/1990 e meu cpf é 529.982.247-25",
        "52998224725 15/05/1990",
        "52998224725 15051990",
    ],
)
def test_every_way_of_writing_the_same_day(text: str) -> None:
    match = extract_date(text)
    assert match is not None
    assert match.value == BIRTHDATE
    assert match.ambiguous is False


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("2001-02-03", date(2001, 2, 3)),  # era gravada como 01/02/2003
        ("1º de maio de 1990", date(1990, 5, 1)),
        ("primeiro de maio de 1990", date(1990, 5, 1)),
        ("March 22, 1985", date(1985, 3, 22)),
        ("1 June 1990", date(1990, 6, 1)),
        ("2 Dec 1990", date(1990, 12, 2)),
        ("Sept 3 1988", date(1988, 9, 3)),
    ],
)
def test_other_dates(text: str, expected: date) -> None:
    match = extract_date(text)
    assert match is not None and match.value == expected


@pytest.mark.parametrize(
    "text",
    [
        "não sei",
        "ontem",
        "15/51/990",  # o que a máscara antiga do front mandava
        "19/90/0515",
        "31/02/1990",
        "1.500.000",
        "R$ 10.000,00",
        "13000-000",
        "529.982.247-25",
        "123 456 789 09",
        "11 98765-4321",
    ],
)
def test_not_a_date(text: str) -> None:
    assert extract_date(text) is None


def test_impossible_day_is_different_from_no_date() -> None:
    """ "31/02" merece "essa data não existe", não "não entendi"."""
    parts = find_dates("31/02/1990")
    assert [(p.day, p.month, p.year) for p in parts] == [(31, 2, 1990)]
    assert parts[0].as_date() is None


def test_swappable_day_and_month_are_flagged_and_stay_day_first() -> None:
    match = extract_date("05/06/1990")
    assert match is not None
    assert match.value == date(1990, 6, 5)
    assert match.ambiguous is True
    assert extract_date("05/05/1990").ambiguous is False  # trocar não muda nada


@given(st.dates(min_value=date(1920, 1, 1), max_value=date(2026, 12, 31)))
def test_day_first_round_trip(value: date) -> None:
    match = extract_date(f"nasci em {value:%d/%m/%Y}, ok?")
    assert match is not None and match.value == value
    assert extract_date(value.isoformat()).value == value
    assert extract_date(f"{value:%d%m%Y}").value == value


@given(st.dates(min_value=date(1920, 1, 1), max_value=date(2026, 12, 31)))
def test_month_names_are_never_ambiguous(value: date) -> None:
    english = (
        "January February March April May June July August September October November December"
    )
    name = english.split()[value.month - 1]
    for text in (f"{name} {value.day}, {value.year}", f"{value.day} {name} {value.year}"):
        match = extract_date(text)
        assert match is not None and match.value == value and match.ambiguous is False
