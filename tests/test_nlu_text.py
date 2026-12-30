"""Normalização: uma forma só para comparar, seja qual for o teclado do cliente."""

import pytest
from hypothesis import given
from hypothesis import strategies as st

from src.nlu.text import clauses, clean, compose, contains_word, fold


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("I don't want it", "i do not want it"),
        ("I don’t want it", "i do not want it"),  # apóstrofo curvo do celular
        ("i dont want it", "i do not want it"),
        ("that's wrong", "that is wrong"),
        ("thats wrong", "that is wrong"),
        ("I'm 34 and I've two kids", "i am 34 and i have two kids"),
        ("can't, won't, cannot", "can not will not can not"),
        ("let's go", "let us go"),
        ("self-employed", "self employed"),
        ("Tô com quanto?", "estou com quanto"),
        ("ñ quero", "nao quero"),
        ("n quero", "nao quero"),
        ("vc pode ver pra mim?", "voce pode ver para mim"),
        ("AÇÃO   Já!", "acao ja"),
    ],
)
def test_clean(text: str, expected: str) -> None:
    assert clean(text) == expected


@pytest.mark.parametrize(
    "text", ["my income's wrong", "it's", "my wife’s salary", "what's this", "let's fix it"]
)
def test_no_apostrophe_leaves_a_loose_s(text: str) -> None:
    """O "s" que sobrava da contração era lido como a abreviação de "sim"."""
    assert "s" not in clean(text).split()


def test_to_without_accent_stays_the_english_preposition() -> None:
    assert clean("raise it to 900") == "raise it to 900"


def test_clauses_do_not_split_numbers() -> None:
    assert clauses("ganho 8.500,50, gasto 3 mil. sou CLT") == [
        "ganho 8 500 50",
        "gasto 3 mil",
        "sou clt",
    ]
    assert clauses("sim, mas a renda é 7 mil") == ["sim", "mas a renda e 7 mil"]


def test_automatic_plural_skips_short_words() -> None:
    assert contains_word("meus limites", "limite")
    assert not contains_word("what about his account", "hi")
    assert not contains_word("eles e nos", "no")


@given(st.text(max_size=80))
def test_fold_keeps_every_index_valid(text: str) -> None:
    """Os extratores recortam o texto original com índices do texto dobrado."""
    assert len(fold(text)) == len(compose(text))


@given(st.text(max_size=80))
def test_clean_is_idempotent(text: str) -> None:
    assert clean(clean(text)) == clean(text)
