"""Palavras de controle: o que confirma, recusa, cancela ou encerra.

As entradas vêm das conversas em que os críticos quebraram a versão anterior: o "s" de
"that's wrong" salvava um perfil errado, "minha esposa falou" encerrava a sessão e
"cancel" não cancelava nada.
"""

import pytest
from hypothesis import given
from hypothesis import strategies as st

from src.nlu.control import control, goes_back, is_soft_yes

MESSAGES: dict[str | None, list[str]] = {
    "cancel": [
        "cancelar",
        "cancela",
        "voltar",
        "menu",
        "deixa pra lá",
        "deixa pra lá, 12 mil é muito",
        "esquece",
        "cancel",
        "stop",
        "quit",
        "never mind",
        "nevermind",
        "exit",
        "I want to cancel",
        "ok, cancela",
        "ok, cancel",
        "cancel please",
        "não quero mais",
        "quero parar",
        "voltar ao menu",
        "go back",
        "ah, cancela por favor",
        "I changed my mind",
    ],
    "yes": [
        "sim",
        "s",
        "S",
        "y",
        "yes",
        "yeah",
        "yep",
        "sure",
        "go ahead",
        "ok",
        "OK!",
        "pode",
        "pode gravar",
        "confirmo",
        "tudo certo",
        "beleza",
        "certinho",
        "uhum",
        "👍",
        "👍🏽",
        "isso mesmo",
        "quero sim",
        "sim, por favor",
        "yes please",
        "sim, no meu cartão",
        "sim, no banco",
        "pode ser no cartão?",
        "claro",
        "com certeza",
        "vamos lá!",
        "bora",
        "quero, pode continuar",
        "pode mandar ver",
        "tenho sim",
        "tenho sim, no cartão",
        "sim quero",
        "pode ser, vou ao cinema com ele",
        "that's right",
        "yes, that's correct",
        "acho que sim",
        "aceito",
    ],
    "no": [
        "não",
        "nao",
        "n",
        "no",
        "No.",
        "nope",
        "no thanks",
        "no, thanks",
        "no, that's ok",
        "not now",
        "maybe later",
        "agora não, obrigado",
        "não, obrigado",
        "não, valeu",
        "that's wrong",
        "thats wrong",
        "that's not right",
        "there's a mistake",
        "no, there's a mistake",
        "está errado",
        "tá errado",
        "não, 20 mil é muito",
        "não, a renda é 7 mil",
        "não quero",
        "não quero isso agora",
        "dispenso",
        "depois",
        "mais tarde",
        "nem",
        "não, vou ver o jogo",
        "não precisa",
        "👎",
        "I don't think so",
        "acho que não",
        "por enquanto não",
        "no way",
    ],
    "goodbye": [
        "tchau",
        "obrigado, tchau",
        "era só isso",
        "era só isso, obrigado",
        "era isso, obrigado",
        "pode encerrar",
        "finalizar atendimento",
        "quero sair",
        "falou",
        "até logo",
        "não, era só isso",
        "não, tchau",
        "goodbye",
        "bye",
        "see you later",
        "I'm done",
        "that's all, thanks",
        "não preciso de mais nada",
        "por hoje é só",
        "encerrar",
    ],
    "human": [
        "atendente",
        "quero falar com um atendente",
        "quero falar com uma pessoa",
        "human",
        "agent please",
        "I want to talk to a human",
        "can I speak to someone?",
        "talk to a real person",
        "customer service",
    ],
    "repeat": [
        "não entendi",
        "pode repetir?",
        "como assim?",
        "pode explicar melhor?",
        "você pode falar de novo?",
        "what?",
        "can you repeat that?",
        "I don't understand",
        "repeat please",
    ],
    None: [
        "quero sair do vermelho",
        "minha esposa falou que o banco dá desconto",
        "quero encerrar minha conta",
        "já terminei de pagar, posso finalizar a compra no cartão?",
        "show me the menu",
        "my SIM card was cloned",
        "let me show you something",
        "sim, mas a renda é 7 mil",
        "yes, but my income is 9000",
        "my income's 9000 actually",
        "let's fix it",
        "it's",
        "no cartão",
        "no momento tenho dois",
        "hmm talvez",
        "não sei",
        "quem descobriu o brasil?",
        "15000",
        "quero aumentar meu limite",
        "o time do suporte me ligou",
        "what's the weather like?",
        "a renda é 7 mil",
        "banana",
        "what about his account",
        "yes and no",
        "sim, 12 mil",
        "no problem",
        "não tenho dívidas",
        "ok, 12 mil",
        "meu nome é Sim",
        "top 10 investimentos",
        "menos mil",
        "talvez",
        "do you have a real address",
        "hi",
        "oi",
        "obrigado",
        "",
    ],
}


@pytest.mark.parametrize(
    ("message", "expected"),
    [(message, kind) for kind, messages in MESSAGES.items() for message in messages],
)
def test_control(message: str, expected: str | None) -> None:
    assert control(message) == expected


@pytest.mark.parametrize(
    "message",
    [
        "perfeito, mais um robô inútil",
        "ótimo, agora bloquearam meu cartão",
        "great, now my card is blocked",
        "perfect, another useless robot",
    ],
)
def test_a_sarcastic_yes_accepts_nothing(message: str) -> None:
    """Com um cartão de aumento pendente, esta mensagem gravava o aumento."""
    assert control(message) is None


@pytest.mark.parametrize(
    "message", ["ok, pode aumentar", "great, do it", "perfeito, confirma", "ok, raise it", "beleza, manda"]
)
def test_a_loose_yes_that_says_go_ahead_still_accepts(message: str) -> None:
    assert control(message) == "yes"


@pytest.mark.parametrize("message", ["that's wrong", "that's not right", "there's a mistake"])
def test_an_apostrophe_is_never_a_yes(message: str) -> None:
    assert control(message) == "no"


@pytest.mark.parametrize("apostrophe", ["'", "\u2019", "\u2018", "\u02bc", "\u00b4", ""])
def test_every_apostrophe_means_the_same(apostrophe: str) -> None:
    assert control(f"I don{apostrophe}t want it") == "no"


def test_a_soft_yes_is_not_an_acceptance_with_an_object() -> None:
    """Um "ok, obrigado" fecha um assunto; "quero sim" aceita uma oferta."""
    assert is_soft_yes("ok")
    assert not is_soft_yes("quero sim")


@given(st.text(max_size=60))
def test_any_text_is_answered_without_crashing(message: str) -> None:
    assert control(message) in {"cancel", "yes", "no", "goodbye", "human", "repeat", None}


@given(
    st.sampled_from(["sim", "yes", "ok", "sure", "claro"]),
    st.integers(min_value=100, max_value=10**6),
)
def test_a_yes_that_carries_a_number_is_not_a_plain_yes(word: str, amount: int) -> None:
    """Um "sim, 12 mil" muda o valor da oferta: aceitar a antiga gravaria o errado."""
    assert control(f"{word}, {amount}") is None


# ------------------------------------------------------------------ entradas da revisão

REVIEW: list[tuple[str, str | None]] = [
    # Uma pergunta não confirma nem encerra
    ("certo?", None),
    ("ok?", None),
    ("sim?", None),
    ("right?", None),
    ("está certo isso?", None),
    ("só isso?", None),
    ("that's it?", None),
    ("pode ser no cartão?", "yes"),
    ("pode cancelar?", "cancel"),
    # O "não" de reflexo não é uma recusa, nem um sim
    ("não, está certo", None),
    ("no, that's right", None),
    ("não, por favor", "no"),
    ("no, please", "no"),
    ("não, obrigado", "no"),
    # Ênfase
    ("siiim", "yes"),
    ("yesss", "yes"),
    ("nãooo", "no"),
    ("naum", "no"),
    ("no momento sim", "yes"),
    ("no momento não", "no"),
    # Dizer a profissão não é pedir um atendente, e "uma pessoa" é um dependente
    ("trabalho como atendente", None),
    ("sou atendente de telemarketing", None),
    ("I work as a customer service representative", None),
    ("uma pessoa", None),
    ("quero um humano", "human"),
    ("I want a human", "human"),
    ("quero falar com uma pessoa", "human"),
    ("não quero falar com robô", "human"),
    ("ok thanks bye", "goodbye"),
    ("volta pro menu", "cancel"),
    ("não cancela", None),
]


@pytest.mark.parametrize(("message", "expected"), REVIEW)
def test_answers_found_in_review(message: str, expected: str | None) -> None:
    assert control(message) == expected


@given(st.sampled_from(["sim", "ok", "certo", "yes", "right", "pode gravar", "tudo certo"]))
def test_a_question_mark_takes_the_yes_away(answer: str) -> None:
    assert control(answer) == "yes"
    assert control(f"{answer}?") is None


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("sorry", "repeat"),
        ("sorry, what?", "repeat"),
        ("sorry, my cpf is 123.456.789-09", None),
        ("sorry, I meant 7000", None),
        ("sorry, no", "no"),
        ("desculpa, cancela", "cancel"),
    ],
)
def test_an_apology_is_not_the_message(text: str, expected: str | None) -> None:
    """ "Sorry, my cpf is ..." só repetia a pergunta, e o CPF novo se perdia."""
    assert control(text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("voltar", True), ("quero voltar", True), ("voltar uma pergunta", True), ("errei", True),
        ("go back", True), ("previous question", True), ("I made a mistake", True),
        ("voltar ao menu", False), ("back to menu", False), ("cancelar", False), ("cancel", False),
    ],
)  # fmt: skip
def test_going_back_is_not_giving_up(text: str, expected: bool) -> None:
    assert goes_back(text) is expected
