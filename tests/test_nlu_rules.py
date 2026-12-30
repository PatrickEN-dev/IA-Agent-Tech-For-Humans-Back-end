"""O classificador e a última porta antes do dinheiro.

`NO_ACTION` são as frases em que os críticos viram o limite mudar sem ninguém pedir:
bastava "limite" e um número na mesma mensagem.
"""

import json
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from src.nlu.rules import INTENTS, PRECEDENCE, classify, is_negated, is_question
from src.services.llm_service import LLMService, NaturalLanguageParser

EVALS = Path(__file__).resolve().parent.parent / "evals"

NO_ACTION: list[tuple[str, str | None]] = [
    ("eu não quero aumentar meu limite para 900", "reject"),
    ("não quero aumentar meu limite para 900", "reject"),
    ("por favor não aumentar meu limite para 900", "reject"),
    ("do not increase my limit to 900", "reject"),
    ("please don't raise my limit to 900", "reject"),
    ("please don’t raise my limit to 900", "reject"),
    ("I never asked to increase my limit to 900, who did that?", "explain_decision"),
    ("meu limite era 900, por que baixou?", "explain_decision"),
    ("why is my limit not 900 anymore?", "explain_decision"),
    ("por que meu limite não é 12 mil?", "explain_decision"),
    ("não quero 12 mil não, é muito", "reject"),
    ("deixa pra lá, 12 mil é muito", "reject"),
    ("eu não quero aumentar meu limite pra 12 mil", "reject"),
    ("gastei 9 mil do meu limite, quanto sobra?", "credit_limit"),
    ("tenho 12 mil de limite?", "credit_limit"),
    ("meu limite não era 4500?", "credit_limit"),
    ("quero aumentar o limite do pix para 10 mil", "unsupported_service"),
    ("tô devendo 12 mil no banco, o que eu faço?", None),
    ("mudei de endereço, meu cep agora é 13000-000", None),
    ("ganho 11 mil por mês, quanto você libera?", None),
]


@pytest.mark.parametrize(("message", "intent"), NO_ACTION)
def test_a_number_near_the_word_limit_is_not_a_request(message: str, intent: str | None) -> None:
    assert classify(message).intent == intent
    value, _ = NaturalLanguageParser.parse_limit_value(message)
    assert value is None


@pytest.mark.parametrize(
    ("message", "value"),
    [
        ("quero aumentar meu limite para 12 mil", 12000),
        ("quero passar meu limite de 8 mil para 12 mil", 12000),
        ("can you raise my limit to 10k?", 10000),
        ("pode aumentar meu limite para 10 mil?", 10000),
        ("quero limite de 10 mil, não de 12", 10000),
        ("então pode ser 1000", 1000),
        ("e 1000?", 1000),
        ("$10,000", 10000),
        ("vinte e cinco mil", 25000),
    ],
)
def test_a_real_request_still_carries_its_value(message: str, value: float) -> None:
    assert NaturalLanguageParser.parse_limit_value(message)[0] == value


@pytest.mark.parametrize(
    ("message", "expected_fragment"),
    [
        ("900 dollars", "reais"),
        ("800 euros", "reais"),
        ("10 mil ou 12 mil", "um valor só"),
        ("mais 2 mil", "valor total"),
    ],
)
def test_an_unusable_value_says_why(message: str, expected_fragment: str) -> None:
    value, reply = NaturalLanguageParser.parse_limit_value(message)
    assert value is None
    assert expected_fragment in reply


@given(st.integers(min_value=100, max_value=900_000), st.sampled_from(["pt", "en"]))
def test_a_refusal_never_yields_a_value(amount: int, language: str) -> None:
    message = {
        "pt": f"não quero aumentar meu limite para {amount}",
        "en": f"don't raise my limit to {amount:,}",
    }[language]
    assert NaturalLanguageParser.parse_limit_value(message)[0] is None


def test_a_refusal_remembers_what_was_refused() -> None:
    match = classify("não quero aumentar meu limite")
    assert (match.intent, match.negated) == ("reject", "request_increase")


@pytest.mark.parametrize(
    ("message", "intent"),
    [
        ("não quero a entrevista, quero aumentar o limite", "request_increase"),
        ("não, quero ver o câmbio", "exchange_rate"),
        ("perfil ou câmbio?", None),
        ("quero diminuir meu limite de 12 mil para 8 mil", "decrease_limit"),
        ("quero passar meu limite de 12 mil para 8 mil", "decrease_limit"),
        ("roubaram meu cartão", "urgent_security"),
        ("tem uma compra que eu não fiz na minha fatura", "urgent_security"),
        ("fizeram um pix da minha conta", "urgent_security"),
        ("quero sair do vermelho", None),
        ("minha esposa falou que o banco dá desconto", None),
        ("that's wrong", "reject"),
        ("show me the menu", None),
        ("improve my score", "interview"),
        ("raise my limit", "request_increase"),
        ("I'd like a higher limit", "request_increase"),
        ("bump my limit up", "request_increase"),
        ("I need more credit", "request_increase"),
        ("increasing my limit", "request_increase"),
        ("new zealand dollar", "exchange_rate"),
    ],
)
def test_meaning_over_loose_words(message: str, intent: str | None) -> None:
    assert classify(message).intent == intent


@pytest.mark.parametrize(
    ("message", "terms"),
    [
        ("quero aumentar meu limite", {"aumentar", "limite"}),
        ("roubaram meu cartão", {"roubaram", "cartao"}),
        ("raise my limit please", {"raise", "limit"}),
    ],
)
def test_the_match_shows_the_words_that_decided(message: str, terms: set[str]) -> None:
    match = classify(message)
    assert terms <= set(match.terms)
    assert match.intent in match.scores


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("qual meu limite?", True),
        ("quero saber meu limite", True),
        ("what is my limit", True),
        ("tenho 12 mil de limite?", True),
        ("pode aumentar meu limite para 10 mil?", False),
        ("can you raise my limit?", False),
        ("how do I raise my limit?", False),
        ("e 1000?", False),
        ("quero 10 mil", False),
        ("do not raise my limit", False),
    ],
)
def test_a_polite_request_is_not_a_question(message: str, expected: bool) -> None:
    assert is_question(message) is expected


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("não quero aumentar", True),
        ("I don't want a higher limit", True),
        ("não quero 10 mil, quero 12 mil", False),
        ("não consigo aumentar meu limite", False),
        ("não dá pra aumentar meu limite?", False),
        ("why won't you raise my limit", False),
        ("quero aumentar", False),
    ],
)
def test_negation_refuses_only_what_it_denies(message: str, expected: bool) -> None:
    assert is_negated(message) is expected


def test_every_banking_intent_has_a_place_in_the_precedence() -> None:
    conversational = {"thanks", "greeting", "goodbye", "confirm", "reject", "off_topic"}
    assert set(PRECEDENCE) == set(INTENTS) - conversational


@pytest.mark.parametrize(
    ("message", "intent"),
    [
        ("fui assaltado no jogo e levaram tudo", None),
        ("quero falar com uma pessoa", None),
        ("quero diminuir meu limite", None),
        ("qual meu limite?", "credit_limit"),
        ("não quero aumento", "request_increase"),
    ],
)
def test_the_old_orchestrator_only_hears_intents_it_knows(
    message: str, intent: str | None
) -> None:
    """`None` leva ao menu; um rótulo que ele não conhece levaria a lugar nenhum."""
    assert LLMService().classify_with_rules(message) == intent


def test_homographs_never_decide_alone() -> None:
    rows = [json.loads(line) for line in (EVALS / "homographs.jsonl").open(encoding="utf-8")]
    wrong = [
        (row["trap"], row["text"], classify(row["text"]).intent)
        for row in rows
        if (classify(row["text"]).intent or "other") != row["intent"]
    ]
    assert wrong == []


@given(st.text(max_size=80))
def test_any_text_is_classified_without_crashing(message: str) -> None:
    match = classify(message)
    assert match.intent is None or match.intent in INTENTS
