"""Assunto de fora do banco, pedido de esclarecimento e a oferta que está em pé.

O que está em jogo não é a etiqueta: "quero" e "pode" são palavras de aceite, então uma
pergunta sobre futebol feita logo depois de "deseja solicitar aumento?" aceitava a oferta.
"""

import importlib.util
from pathlib import Path

import pytest
from httpx import AsyncClient

from src.services.llm_service import LLMService
from tests.test_conversation_ux import authenticate, say

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location(
    "eval_intents", ROOT / "scripts" / "eval_intents.py"
)
eval_intents = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(eval_intents)

service = LLMService()
ALL_CASES = [
    case
    for name in ("intents.jsonl", "intents_holdout.jsonl")
    for case in eval_intents.load_cases(ROOT / "evals" / name)
]


def test_nothing_a_customer_needs_is_called_off_topic() -> None:
    wrong = [
        case.text
        for case in ALL_CASES
        if case.intent != "off_topic" and service.classify_with_rules(case.text) == "off_topic"
    ]
    assert wrong == []


def test_conta_is_banking_as_a_noun_but_not_as_a_verb() -> None:
    assert service.classify_with_rules("minha conta foi clonada no jogo") != "off_topic"
    assert service.classify_with_rules("me conta uma piada") == "off_topic"


def test_open_trivia_is_left_for_the_llm() -> None:
    assert service.classify_with_rules("quem descobriu o brasil?") is None


@pytest.mark.parametrize(
    ("message", "intent"),
    [
        ("não, vou ver o jogo", "reject"),
        ("não quero, tenho jogo agora", "reject"),
        # `confirm` pode gravar. Um "sim" com outro assunto tem a mesma forma da ironia ("claro, e a
        # terra é plana"), e perguntar de novo custa menos.
        ("pode ser, vou ao cinema com ele", None),
        ("bom dia, que calor!", "greeting"),
    ],
)
def test_answer_before_the_comma_wins_over_the_comment_after_it(
    message: str, intent: str | None
) -> None:
    assert service.classify_with_rules(message) == intent


@pytest.mark.parametrize(
    "message",
    [
        "fui assaltado no jogo e levaram tudo",
        "você é real ou é golpe?",
        "sou professor de matemática",
        "trabalho com música",
    ],
)
def test_someone_who_needs_help_is_not_told_it_is_off_topic(message: str) -> None:
    assert service.classify_with_rules(message) is None


class TestPendingOffer:
    """`meu limite` termina perguntando "Deseja solicitar aumento de limite?"."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "message", ["você pode me contar uma piada?", "quero saber o placar do jogo"]
    )
    async def test_off_topic_does_not_accept_it(
        self, client: AsyncClient, message: str
    ) -> None:
        session_id = await authenticate(client)
        await say(client, session_id, "meu limite")

        data = await say(client, session_id, message)
        assert data["state"] == "authenticated"
        assert "assuntos do banco" in data["message"]

    @pytest.mark.asyncio
    async def test_off_topic_does_not_discard_it(self, client: AsyncClient) -> None:
        session_id = await authenticate(client)
        await say(client, session_id, "meu limite")
        await say(client, session_id, "me conta uma piada")

        data = await say(client, session_id, "sim")
        assert data["state"] == "credit_increase_flow"

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "message",
        ["pode repetir?", "não entendi", "pode explicar?", "quero falar com uma pessoa"],
    )
    async def test_asking_for_something_else_is_not_an_answer(
        self, client: AsyncClient, message: str
    ) -> None:
        session_id = await authenticate(client)
        await say(client, session_id, "meu limite")

        data = await say(client, session_id, message)
        assert data["state"] == "authenticated"
        assert "sim ou não" in data["message"]


@pytest.mark.asyncio
async def test_off_topic_without_an_offer_explains_the_scope(client: AsyncClient) -> None:
    session_id = await authenticate(client)
    data = await say(client, session_id, "vai chover amanhã?")
    assert data["state"] == "authenticated"
    assert "só consigo ajudar com assuntos do banco" in data["message"]


def test_label_floor_catches_what_the_average_hides() -> None:
    cases = [eval_intents.Case("a", "confirm")] * 98 + [eval_intents.Case("b", "off_topic")] * 2
    result = eval_intents.Result("regras")
    for case in cases:
        result.record(case.intent, "confirm", case.text)

    assert result.accuracy == 0.98
    scores = eval_intents.score_per_label(cases, result)
    assert eval_intents.labels_below(scores, 80) == ["off_topic"]
