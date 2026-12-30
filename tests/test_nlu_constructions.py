"""O assunto sozinho não decide: cada grupo daqui mostra uma construção e o seu vizinho mudo.

As frases foram escritas para estes testes. Nenhuma veio de um conjunto de avaliação: um teste
com a frase do conjunto provaria que a decoramos.
"""

import pytest

from src.nlu.rules import classify
from src.nlu.text import marked_clauses
from src.services.llm_service import LLMService


def _check(message: str, expected: str | None) -> None:
    match = classify(message)
    assert match.intent == expected, match


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        # Um comentário com a palavra "limite" não consulta nada.
        ("limite é limite né", None),
        ("my limit was fine until now", None),
        ("the limit does not exist", None),
        ("does my friend's limit go up every year?", None),
        # A mensagem inteira é o assunto: isso já é pedir.
        ("limit?", "credit_limit"),
        ("e meu limite?", "credit_limit"),
        # Um verbo de ver ou saber, ou uma pergunta de valor.
        ("poderia informar o meu limite atual?", "credit_limit"),
        ("I want to know the limit on my card", "credit_limit"),
        ("já esqueci meu limite", "credit_limit"),
        ("tenho limite pra uma compra de 800?", "credit_limit"),
        ("quanto sobrou do limite depois da compra de ontem?", "credit_limit"),
    ],
)
def test_the_limit_needs_a_lookup(message: str, expected: str | None) -> None:
    _check(message, expected)


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("falaram que score é bobagem", None),
        ("quanto é meu score hoje", "score_info"),
        ("what is a good score to have", "score_info"),
        ("does closing a card lower the score?", "score_info"),
        ("o que derruba o score", "score_info"),
    ],
)
def test_the_score_needs_a_question(message: str, expected: str | None) -> None:
    _check(message, expected)


def test_the_current_chat_shows_the_score_in_the_limit_screen() -> None:
    """O orquestrador ainda não conhece `score_info`; a tela de limite mostra os dois."""
    assert classify("quanto é meu score hoje").intent == "score_info"
    assert LLMService().classify_with_rules("quanto é meu score hoje") == "credit_limit"


@pytest.mark.parametrize(
    "message",
    [
        # O valor diz quanto, mas não se sobe ou desce.
        "quero só 500 de limite",
        "coloca o limite em 900 que tá bom",
        "I want 1000 of limit, I don't like to owe",
        # Opinião e notícia sobre aumento.
        "aumento de limite é cilada",
        "a higher limit is dangerous for me",
        "recebi um email falando de aumento de limite",
        "if you raise my limit I'm leaving",
    ],
)
def test_an_unclear_direction_changes_nothing(message: str) -> None:
    _check(message, None)


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("quero mais ou menos 5 mil de limite", "request_increase"),
        ("queria pelo menos 4 mil de limite", "request_increase"),
        ("I need a limit of more or less 6k", "request_increase"),
        ("my new card came with a low limit, please raise it", "request_increase"),
        ("the limit you gave me is a joke, make it bigger", "request_increase"),
        ("consegue me arrumar mais limite?", "request_increase"),
        ("tira esse aumento de limite", "decrease_limit"),
        ("não preciso desse limite todo", "decrease_limit"),
        ("I don't need such a high limit", "decrease_limit"),
        ("please set a lower limit, I'm spending like crazy", "decrease_limit"),
        ("reduz meu limite pela metade", "decrease_limit"),
    ],
)
def test_the_direction_comes_from_the_verb_or_the_reason(message: str, expected: str) -> None:
    _check(message, expected)


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("gostaria de entender os motivos do indeferimento", "explain_decision"),
        ("foi meu score que barrou?", "explain_decision"),
        ("was it my income that made you say no?", "explain_decision"),
        ("baseado em que vocês deram esse valor?", "explain_decision"),
        ("se minha renda fosse maior teria passado?", "explain_decision"),
        ("what can I do to be approved next time?", "explain_decision"),
        # Só a decisão, ou a decisão de outra pessoa.
        ("eles negaram meu visto", None),
        ("they said no to my cousin because he has debts", None),
    ],
)
def test_a_reason_needs_the_decision_and_the_cause(message: str, expected: str | None) -> None:
    _check(message, expected)


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("cadê minha resposta?", "request_status"),
        ("I applied since Monday, still no answer", "request_status"),
        ("pedi aumento semana passada, já resolveram?", "request_status"),
        ("did the limit change I asked for happen?", "request_status"),
        ("ainda não me responderam sobre o aumento", "request_status"),
        # Um pedido novo, ou um que não é de crédito.
        ("posso fazer outro pedido?", None),
        ("can I make a request?", None),
        ("pedi demissão ontem", None),
    ],
)
def test_progress_needs_a_request_already_made(message: str, expected: str | None) -> None:
    _check(message, expected)


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("minha fatura tem compra que não é minha", "urgent_security"),
        ("a guy called pretending to be from the bank", "urgent_security"),
        ("alguém fez um empréstimo no meu nome", "urgent_security"),
        ("tenho medo de golpe", None),
        ("all my money is gone by the 5th lol", None),
        ("I use the card every day", None),
    ],
)
def test_fraud_needs_someone_else_moving_the_money(message: str, expected: str | None) -> None:
    _check(message, expected)


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("quero atualizar minha renda, agora ganho 5 mil", "interview"),
        ("minha situação financeira mudou, posso atualizar?", "interview"),
        ("please reassess me, my income is better now", "interview"),
        ("gostaria de falar com um funcionário", "human_handoff"),
        ("is there a number I can ring?", "human_handoff"),
        ("meu gerente é chato", None),
        ("are you busy", None),
    ],
)
def test_the_profile_and_a_person(message: str, expected: str | None) -> None:
    _check(message, expected)


def test_why_not_accepts_only_after_a_yes() -> None:
    """ "Why not" sozinho pergunta o motivo; depois de "sure" é uma resposta."""
    assert classify("okay sure, why not").intent != "explain_decision"
    assert classify("why not?").intent != "confirm"


def test_each_clause_keeps_its_own_question_mark() -> None:
    assert marked_clauses("Subiu? Não vi nada. E agora?") == [
        ("subiu", True),
        ("nao vi nada", False),
        ("e agora", True),
    ]
