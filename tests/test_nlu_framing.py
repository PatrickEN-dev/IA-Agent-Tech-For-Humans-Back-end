"""Falar de uma mudança não é pedi-la, e "sim, se for grátis" não é um sim.

`evals/hostile.jsonl` foi escrito para derrubar as regras: frases inocentes com as palavras de uma
ação, condições, relatos, ironia, o limite dos outros, dois assuntos e palavras que existem nos dois
idiomas. `accepts` traz os rótulos que também servem; abster-se serve sempre, menos nos pedidos de
verdade (`must_answer`), que estão ali para a regra não passar calando tudo.
"""

import json
from pathlib import Path

import pytest

from src.conversation.flows.credit import asks_for_something
from src.nlu import framing
from src.nlu.amounts import extract_amount
from src.nlu.control import control
from src.nlu.rules import classify, only_mentions_a_change

HOSTILE = [
    json.loads(line)
    for line in (Path(__file__).parent.parent / "evals" / "hostile.jsonl").read_text(encoding="utf-8").splitlines()
]


def test_no_hostile_message_gets_a_label_it_does_not_ask_for() -> None:
    wrong = [
        (found, case["text"])
        for case in HOSTILE
        if (found := classify(case["text"]).intent) is not None and found not in case["accepts"]
    ]
    assert wrong == []


def test_a_real_request_is_still_answered() -> None:
    silent = [case["text"] for case in HOSTILE if case["must_answer"] and classify(case["text"]).intent is None]
    assert silent == []


@pytest.mark.parametrize(
    "message",
    [
        "consegue melhorar meu limite?",
        "vocês liberam mais limite?",
        "quero que meu limite seja maior",
        "tem aumento de limite disponível pra mim?",
        "queria um limite maior",
        "meu limite tá baixo, dá pra aumentar?",
        "como faço pra aumentar meu limite?",
        "can you improve my limit?",
        "am I eligible for a higher limit?",
        "do I qualify for a limit increase?",
        "my limit is too low, can you increase it?",
        "how can I get a higher limit?",
    ],
)
def test_the_everyday_ways_of_asking_for_more(message: str) -> None:
    """Calar é barato, mas não no pedido que quase todo visitante faz primeiro."""
    assert classify(message).intent == "request_increase"


@pytest.mark.parametrize(
    ("before", "asks"),
    [
        ("", True),
        ("por favor ", True),
        ("meu salario subiu e quero ", True),
        ("could you please ", True),
        ("fui ", False),
        ("o botao de ", False),
        ("gente que ", False),
        ("i tried to ", False),
        ("quero saber quem mandou ", False),
    ],
)
def test_a_request_has_a_form(before: str, asks: bool) -> None:
    """O que vem antes do verbo diz se alguém o pede."""
    assert (framing.says_it_wants(before) or framing.opens_the_order(before)) is asks


@pytest.mark.parametrize(
    ("message", "asks"),
    [
        ("a higher limit please", True),
        ("the higher limit came with a new fee", False),
        ("aumento de limite urgente", True),
        ("o aumento de limite veio com tarifa nova", False),
    ],
)
def test_a_noun_asks_only_when_nothing_is_said_about_it(message: str, asks: bool) -> None:
    assert (classify(message).intent == "request_increase") is asks


@pytest.mark.parametrize(
    "message",
    [
        'meu gerente falou "aumenta o limite pra 10 mil" e eu achei estranho',
        "a propaganda dizia aumente seu limite para 8 mil",
        "quando eu arrumar emprego peço limite de 9 mil",
        "back in June you set my limit to 2000",
        "raise Peter's limit to 5000",
        "aumenta o limite da Joana pra 5 mil",
        "já tive limite de 12 mil em outro banco",
        "o aluguel vai subir pra 1800",
        "parabéns, limite de 200 reais",
        "sonho com um limite de 20 mil",
        "according to your site I could get a limit of 10000",
    ],
)
def test_an_amount_in_passing_is_never_the_new_limit(message: str) -> None:
    """A classificação se abstém, e abster-se deixava o valor passar para o fluxo de aumento."""
    assert only_mentions_a_change(message)
    assert not asks_for_something(message)


@pytest.mark.parametrize(
    ("message", "value"),
    [
        ("talvez 5 mil", 5000),
        ("acho que 5 mil", 5000),
        ("o gerente disse 5 mil", 5000),
        ("se der, 8 mil", 8000),
        ("aumenta pra 12 mil", 12000),
        ("maybe 5000", 5000),
    ],
)
def test_a_hesitant_answer_still_carries_its_value(message: str, value: float) -> None:
    """Sem falar de limite nem de mudança, o valor responde à pergunta que está aberta."""
    amount = extract_amount(message)
    assert asks_for_something(message) and amount is not None and amount.value == value


@pytest.mark.parametrize(
    ("message", "command"),
    [
        ("sim, se não tiver custo", None),
        ("yes, once my husband agrees", None),
        ("sim, espera", None),
        ("tchau, espera, tenho mais uma pergunta", None),
        ("bye, oh wait, one more question", None),
        ("tchau não", None),
        ("sim, no cartão", "yes"),
        ("tchau, obrigado", "goodbye"),
        ("bye, have a nice day", "goodbye"),
    ],
)
def test_what_comes_after_can_take_the_command_back(message: str, command: str | None) -> None:
    assert control(message) == command


def test_do_i_need_is_not_an_owner() -> None:
    """ "Score do I need" tinha a forma de "score do João", e a pergunta caía no menu."""
    assert classify("what score do I need to get a 20000 limit?").intent == "score_info"
    assert classify("score do João").intent is None


@pytest.mark.parametrize(
    ("message", "intent"),
    [
        ("desisti", "reject"),
        ("quero aumentar meu limite, não, desisti", "reject"),
        ("eu ia pedir pra baixar o limite mas desisti", None),
        ("quase pedi aumento de limite, mas desisti", None),
    ],
)
def test_giving_up_needs_a_request_to_give_up(message: str, intent: str | None) -> None:
    assert classify(message).intent == intent
