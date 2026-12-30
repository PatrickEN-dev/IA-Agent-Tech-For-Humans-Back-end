"""O classificador e a última porta antes do dinheiro.

`NO_ACTION` são as frases em que os críticos viram o limite mudar sem ninguém pedir:
bastava "limite" e um número na mesma mensagem.
"""

import json
import time
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from src.config import get_settings
from src.nlu.rules import (
    INTENTS,
    PRECEDENCE,
    classify,
    is_for_someone_else,
    is_negated,
    is_question,
)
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
    # Recusas que não usam "não quero" nem "don't"
    ("stop raising my limit to 9000", "reject"),
    ("no need to raise my limit to 9000", "reject"),
    ("I refuse to raise my limit to 9000", "reject"),
    ("parem de aumentar meu limite pra 9 mil", "reject"),
    ("nem pense em aumentar meu limite pra 9 mil", "reject"),
    ("por favor, nada de aumentar meu limite para 9 mil", "reject"),
    ("de jeito nenhum quero limite de 9 mil", "reject"),
    ("12 mil não", "reject"),
    # O que o banco já fez
    ("vocês aumentaram meu limite pra 9 mil sem eu pedir", "explain_decision"),
    ("you raised my limit to 9000 without asking", "explain_decision"),
    ("my limit was raised to 9000", "explain_decision"),
    ("who set my limit to 9000?", "explain_decision"),
    ("my limit dropped to 900", "credit_limit"),
    # O limite de outra pessoa
    ("my wife wants to raise her limit to 9000", None),
    ("minha mãe quer aumentar o limite dela para 9 mil", None),
    ("my friend got his limit raised to 9000", None),
    # Comentários e outros valores
    ("um limite de 9 mil é muito", "credit_limit"),
    ("o limite de 9 mil não me serve", "credit_limit"),
    ("quero sacar 9 mil do limite", "credit_limit"),
    ("comprei uma tv de 9 mil e estourou meu limite", "credit_limit"),
    ("my limit won't cover a 9000 purchase", "credit_limit"),
    ("meus gastos são 9 mil", "interview"),
    ("minha senha é 123456", None),
    ("quanto custa aumentar meu limite para 9 mil?", "request_increase"),
    ("what happens if I raise my limit to 9000", "request_increase"),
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
        ("é possível aumentar meu limite para 9 mil?", 9000),
        ("would it be possible to have a limit of 9k?", 9000),
        ("can't you raise my limit to 9k?", 9000),
        ("9 mil de limite por favor", 9000),
        ("limit 9000", 9000),
        ("I have 5k and want 8k", 8000),
        ("12 mil não, 10 mil", 10000),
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
        ("5000€", "reais"),
        ("5 mil pesos", "reais"),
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


# ------------------------------------------------------------------ entradas da revisão


@pytest.mark.parametrize(
    ("message", "intent"),
    [
        ("quero um limite muito alto", "credit_limit"),  # não é um pedido de redução
        ("my limit is too high", "decrease_limit"),
        ("não perdi meu cartão", None),
        ("my card wasn't stolen", None),
        ("não sei se perdi meu cartão", "urgent_security"),
        ("I don't recognise this charge", "urgent_security"),
        ("someone called asking for my password", "urgent_security"),
        ("alguém ligou pedindo minha senha", "urgent_security"),
        ("apagar minha conta", "unsupported_service"),
        ("trabalho como atendente", None),
        ("are you a real person?", "off_topic"),
    ],
)
def test_labels_fixed_in_review(message: str, intent: str | None) -> None:
    assert classify(message).intent == intent


@pytest.mark.parametrize("piece", ["1/", "a\n", "limite 1 ", "não quero 10 mil, ", "obrigado "])
def test_the_longest_message_does_not_hold_the_server(piece: str) -> None:
    """Antes, 2.000 caracteres de "1/" levavam quatro segundos no laço que atende todos.

    A folga é grande para não depender da máquina: hoje são dezenas de milissegundos.
    """
    message = (piece * 2_000)[: get_settings().max_message_length]
    started = time.perf_counter()
    classify(message)
    assert time.perf_counter() - started < 1.5


# ------------------------------------------------------------------ pedidos sem o verbo

# Frases que pedem uma ação sem dizer "aumentar" nem "baixar". Cada uma vira recusa ou
# pergunta com duas palavras a mais, e aí não pode sobrar pedido nenhum.
_IMPLIED_ACTIONS = {
    "en": ["get more room on my card", "extend my limit to 9k", "set my limit to 2k only",
           "bump me up to 6k"],
    "pt": ["ter mais folga no cartão", "deixar o limite em 1500 no máximo",
           "me subir pra 6 mil"],
}  # fmt: skip
_TURNED_AROUND = {
    "en": ["please don't {}", "never {}", "there's no need to {}", "stop trying to {}",
           "I'm not asking you to {}", "why would I {}?", "what happens if I {}?",
           "who told you to {}?", "is it a good idea to {}?"],
    "pt": ["por favor não {}", "nunca pedi para {}", "prefiro não {}", "para de {}",
           "o que acontece se eu {}?", "vale a pena {}?", "quem mandou {}?"],
}  # fmt: skip


@pytest.mark.parametrize(
    "text",
    [
        frame.format(action)
        for lang, frames in _TURNED_AROUND.items()
        for frame in frames
        for action in _IMPLIED_ACTIONS[lang]
    ],
)
def test_an_implied_request_never_survives_a_refusal_or_a_question(text: str) -> None:
    assert classify(text).intent not in ("request_increase", "decrease_limit", "confirm")


@pytest.mark.parametrize(
    ("text", "intent"),
    [
        ("quero mais folga no cartão", "request_increase"),  # "no" aqui não nega
        ("is my limit too low?", None),
        ("o aumento da gasolina está um absurdo", None),
        ("ganhei um aumento no trabalho", "interview"),
        ("I got a raise", "interview"),
        ("sounds good, but not now", None),
        ("absolutely not", "reject"),
    ],
)
def test_the_words_of_a_request_in_another_sentence(text: str, intent: str | None) -> None:
    found = classify(text).intent
    assert found == intent if intent else found not in ("request_increase", "confirm")


def test_the_implied_requests_are_requests_when_nothing_turns_them_around() -> None:
    """Sem isto o teste de cima passaria com regras que não reconhecem pedido nenhum."""
    found = [
        classify(frame.format(action)).intent
        for lang, frame in (("en", "please {}"), ("pt", "quero {}"))
        for action in _IMPLIED_ACTIONS[lang]
    ]
    assert found == [
        "request_increase", "request_increase", "decrease_limit", "request_increase",
        "request_increase", "decrease_limit", "request_increase",
    ]  # fmt: skip


# ------------------------------------------------------------------ falar não é pedir


@pytest.mark.parametrize(
    "text",
    [
        # condição
        "if you raise my limit to 9,000 I'll cancel the card",
        "if I raise my limit to 9000 will my score drop",
        "before you raise my limit to 9000 explain the fees",
        "se aumentar meu limite pra 9000 eu cancelo o cartão",
        # recusa sem "não"
        "under no circumstances raise my limit to 9000",
        "I'd hate to raise my limit to 9000",
        "don't you lower my limit to 1000",
        "I changed my mind about raising my limit to 9000",
        "no need for a higher limit",
        "mudei de ideia sobre aumentar o limite pra 9000",
        "de forma alguma aumente meu limite pra 9000",
        # desiste no fim
        "I could use a higher limit but not today",
        "I wanted to raise my limit to 9000 but not anymore",
        "raise my limit to 9000... never mind",
        "aumenta meu limite pra 9000, mas hoje não",
        "aumenta meu limite pra 9000, deixa pra lá",
        # medo, opinião, hipótese
        "I'm scared of raising my limit to 9000",
        "tenho medo de aumentar o limite pra 9000",
        "a higher limit would only make me spend more",
        "mais limite só me faria gastar mais",
        "lowering my limit to 1000 would be a disaster",
        "reduzir meu limite pra 1000 seria um absurdo",
        "imagine raising my limit to 9000",
        "duvido que vocês aumentem meu limite pra 9000",
        # o que já foi pedido, ou o que outra pessoa disse
        "last time I asked to raise my limit to 9000 you denied it",
        "you denied my request to raise the limit to 9000",
        "o banco subiu meu limite pra 6 mil sem pedir",
        "vocês me deram mais limite sem eu pedir",
        "ninguém me perguntou se eu queria 9000 de limite",
        "someone called me offering to raise my limit to 9000",
        "me ligaram oferecendo aumentar meu limite pra 9000",
    ],
)
def test_talking_about_a_change_does_not_ask_for_it(text: str) -> None:
    assert classify(text).intent not in ("request_increase", "decrease_limit", "confirm")


@pytest.mark.parametrize(
    "text",
    [
        "does raising my limit to 9000 cost anything",
        "is raising my limit to 9000 a good idea",
        "devo aumentar meu limite pra 9000",
        "compensa aumentar o limite pra 9000",
        "mais limite pra quê",
    ],
)
def test_a_question_without_the_mark_is_still_a_question(text: str) -> None:
    assert is_question(text)


@pytest.mark.parametrize(
    ("text", "intent"),
    [
        ("if you can, raise my limit to 9000", "request_increase"),
        ("if you could raise my limit to 9000 that would be great", "request_increase"),
        ("se puder aumentar meu limite pra 9000 agradeço", "request_increase"),
        ("se der, baixa meu limite pra 1000", "decrease_limit"),
        ("a higher limit would be great", "request_increase"),
        ("mais limite seria ótimo", "request_increase"),
        ("can't you raise my limit to 9000?", "request_increase"),
        ("no need for a review, just raise my limit to 9000", "request_increase"),
        ("I changed my mind, raise my limit to 9000", "request_increase"),
        ("não 8000, quero 9000 de limite", "request_increase"),
        ("tenho medo de gastar demais, reduz meu limite pra 1000", "decrease_limit"),
        ("before I forget, raise my limit to 9000", "request_increase"),
    ],
)
def test_a_polite_or_corrected_request_is_not_lost(text: str, intent: str) -> None:
    assert classify(text).intent == intent
    assert not is_negated(text) and not is_question(text)


@pytest.mark.parametrize(
    "text",
    [
        "raise my wife's limit to 5,000",
        "raise my wife’s limit",
        "increase my mother's credit limit to 5k",
        "raise my mom's card limit to 5000",
        "raise my friend João's limit to 5000",
        "lower my son's limit to 1000",
        "aumenta o limite da minha esposa para 5 mil",
        "aumenta o limite do meu marido",
        "baixa o limite do cartão da minha filha pra 500",
    ],
)
def test_someone_elses_limit_is_never_a_change_to_mine(text: str) -> None:
    """ "My wife's limit" era lido como "my limit", e o cartão propunha mexer no do cliente."""
    assert is_for_someone_else(text)
    assert classify(text).intent not in ("request_increase", "decrease_limit")


@pytest.mark.parametrize(
    "text",
    [
        "raise my limit to 5,000",
        "raise my credit card limit to 5,000",
        "my wife says I need it, raise my limit to 5000",
        "raise my limit above my wife's limit",
        "minha esposa pediu, aumenta meu limite para 5 mil",
        "aumenta meu limite pra ficar igual ao da minha esposa",
    ],
)
def test_mentioning_a_relative_does_not_hide_my_own_request(text: str) -> None:
    assert not is_for_someone_else(text)
    assert classify(text).intent == "request_increase"
