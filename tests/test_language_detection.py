"""Idioma pedido e idioma escrito.

Trocar o idioma de quem não pediu irrita mais do que demorar um turno para trocar, então
metade destas tabelas é sobre não decidir.
"""

import json
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from src.i18n import detect_language, requested_language

EVALS = Path(__file__).resolve().parent.parent / "evals"

REQUESTS: dict[str | None, list[str]] = {
    "en": [
        "speak English", "fala inglês", "pode falar em inglês?", "english", "english?",
        "in english please", "vocês falam inglês?", "do you speak english?", "switch to english",
        "prefiro inglês", "I'd prefer english", "can we do this in english?", "I only speak english",
        "I don't speak portuguese", "I don’t speak Portuguese", "não falo português",
        "sorry, I don't speak Portuguese", "me mostra meu limite em inglês",
        "vocês não falam inglês?", "muda pra inglês", "Can you answer in English?",
    ],
    "pt-BR": [
        "portuguese please", "fala português", "em português", "switch to portuguese",
        "não falo inglês", "I don't speak English", "not in english, in portuguese please",
        "pode responder em português?", "não entendo, português por favor", "não sei falar inglês",
        "eu só falo português",
    ],
    None: [
        "minha professora fala inglês", "como se diz limite em inglês", "I'm an english teacher",
        "quero aprender inglês", "dou aula de inglês", "my english is bad", "meu limite", "hello",
        "tenho um curso de inglês", "trabalho com inglês",
    ],
}  # fmt: skip

MESSAGES: dict[str | None, list[str]] = {
    "en": [
        "what is my limit?", "my limit", "hi", "May 15, 1990", "I'm retired", "yes please",
        "I want to raise my limit to 10,000", "my card was stolen", "ten thousand", "thanks",
        "Good Morning, what is my limit", "I don't want it", "two kids", "no, that's ok",
    ],
    "pt-BR": [
        "qual meu limite?", "meu limite", "oi", "15 de maio de 1990", "quero aumentar",
        "sou aposentado", "obrigado", "dez mil", "Meu Limite", "tenho 2 filhos", "não", "sim",
        "roubaram meu cartão", "dólar para real",
    ],
    None: [
        "ok", "10k", "CLT", "MEI", "USD", "GBP", "no", "real", "top", "show", "score", "",
        "   ", "123", "15/05/1990", "12345678909", "Maria da Silva", "João dos Santos",
        "Maria de Fátima dos Santos", "Marco Silva", "John Smith", "May Santos", "April Smith",
        "USD to", "my limite", "qual limit", "Rosa Rate",
    ],
}  # fmt: skip


@pytest.mark.parametrize(
    ("message", "expected"),
    [(message, locale) for locale, messages in REQUESTS.items() for message in messages],
)
def test_requested_language(message: str, expected: str | None) -> None:
    assert requested_language(message) == expected


@pytest.mark.parametrize(
    ("message", "expected"),
    [(message, locale) for locale, messages in MESSAGES.items() for message in messages],
)
def test_detected_language(message: str, expected: str | None) -> None:
    assert detect_language(message) == expected


def test_a_homograph_never_flips_the_language() -> None:
    rows = [json.loads(line) for line in (EVALS / "homographs.jsonl").open(encoding="utf-8")]
    flipped = [
        row["text"] for row in rows if detect_language(row["text"]) not in (None, row["lang"])
    ]
    assert flipped == []


@given(st.integers(min_value=0, max_value=10**11))
def test_a_number_has_no_language(number: int) -> None:
    assert detect_language(str(number)) is None
    assert detect_language(f"R$ {number:,}") is None


@pytest.mark.parametrize(
    ("message", "locale"),
    [
        ("para de falar inglês", "pt-BR"),
        ("pare de falar em inglês", "pt-BR"),
        ("stop talking in Portuguese", "en"),
        ("stop speaking Portuguese", "en"),
        ("não entendo português", "en"),
        ("I don't understand Portuguese", "en"),
        ("me mostra meu limite em inglês", "en"),
        ("o contrato está em inglês", None),
        ("is the contract in English?", None),
    ],
)
def test_asking_to_stop_is_asking_for_the_other(message: str, locale: str | None) -> None:
    """ "Stop talking in Portuguese" respondia em português."""
    assert requested_language(message) == locale
