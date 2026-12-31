"""Duas coisas na mesma mensagem: nenhuma some em silêncio, e nenhuma é inventada."""

import json
from pathlib import Path

import pytest
from httpx import AsyncClient

from src.nlu.subjects import subjects_in
from tests.chat_helpers import talk_as

EVALS = Path(__file__).parents[1] / "evals"


@pytest.mark.parametrize(
    ("text", "limit", "rate"),
    [
        ("qual meu limite e quanto ta o dolar?", "R$ 8.000,00", "1 USD ="),
        ("quanto tá o euro? e meu limite?", "R$ 8.000,00", "1 EUR ="),
        ("meu limite e o dólar", "R$ 8.000,00", "1 USD ="),
        ("what's my limit and the dollar rate?", "R$ 8,000.00", "1 USD ="),
    ],
)
async def test_two_questions_get_two_answers(client: AsyncClient, text, limit, rate) -> None:
    data = await (await talk_as(client)).say(text)
    assert limit in data["message"] and rate in data["message"]
    # Uma pergunta só no fim: com duas, o "sim" abriria a errada.
    assert data["message"].count("?") == 1


@pytest.mark.parametrize(
    ("text", "rate", "limit"),
    [
        ("Quanto é US$ 5.000 em reais e qual é o meu limite?", "5.000,00 USD =", "R$ 8.000,00"),
        ("How much is US$ 5,000 in reais? And what's my limit?", "5,000.00 USD =", "R$ 8,000.00"),
        ("quanto é 1.250,50 euros em reais, e meu limite?", "1.250,50 EUR =", "R$ 8.000,00"),
    ],
)
async def test_the_dot_inside_an_amount_does_not_cut_it(client, text, rate, limit) -> None:
    """O "5.000" era partido no ponto, e a cotação saía de US$ 5."""
    data = await (await talk_as(client)).say(text)
    assert rate in data["message"] and limit in data["message"]


@pytest.mark.parametrize(
    ("text", "rate"),
    [
        ("cotação do euro e aumentar meu limite para 9 mil", "1 EUR ="),
        ("quero trocar 100 dólares e aumentar meu limite para 9 mil", "100,00 USD ="),
        ("raise my limit to 9000 and show me the euro rate", "1 EUR ="),
    ],
)
async def test_a_question_next_to_a_request(client: AsyncClient, text, rate) -> None:
    """O valor de um assunto não vira o do outro, e o cartão fica por último."""
    data = await (await talk_as(client)).say(text)
    assert data["message"].startswith(rate) and data["proposed_action"]["proposed"] == 9000


@pytest.mark.parametrize(
    ("text", "state", "later"),
    [
        ("quero aumentar o limite e atualizar meu perfil", "credit_increase_flow", "atualizar seu perfil"),
        ("quero atualizar meu perfil e depois aumentar o limite", "interview_income", "aumentar seu limite"),
        ("raise my limit and update my profile", "credit_increase_flow", "update your financial profile"),
    ],
)  # fmt: skip
async def test_two_requests_go_one_at_a_time(client: AsyncClient, text, state, later) -> None:
    data = await (await talk_as(client)).say(text)
    assert data["state"] == state and later in data["message"]


async def test_the_limit_already_shows_the_score(client: AsyncClient) -> None:
    data = await (await talk_as(client)).say("quero saber meu limite e meu score")
    assert "Seu limite atual: R$ 8.000,00\nScore: 720" in data["message"]


async def test_a_service_we_do_not_have_does_not_hide_the_other(client: AsyncClient) -> None:
    data = await (await talk_as(client)).say("quero pagar um boleto e saber meu limite")
    assert "Não cuido de boletos" in data["message"] and "R$ 8.000,00" in data["message"]


async def test_the_request_and_the_dollar(client: AsyncClient) -> None:
    talk = await talk_as(client)
    protocol = (await talk.say("quero 20 mil de limite", "sim"))["decision"]["protocol"]
    data = await talk.say("qual o status do meu pedido e quanto ta o dolar?")
    assert protocol in data["message"] and "1 USD =" in data["message"]


@pytest.mark.parametrize(
    ("text", "later"),
    [("perdi meu cartão e quero saber meu limite", "consultar seu limite"),
     ("my card was stolen and I want to raise my limit", "raise your limit")],
)  # fmt: skip
async def test_theft_still_comes_first_and_sells_nothing(client: AsyncClient, text, later) -> None:
    data = await (await talk_as(client)).say(text)
    assert data["insight"]["code"] == "urgent_security" and later in data["message"]
    assert data["pending_offer"] is None and data["proposed_action"] is None
    assert "8.000" not in data["message"] and "8,000" not in data["message"]


async def test_a_question_inside_the_interview(client: AsyncClient) -> None:
    """A renda entra no perfil, a cotação é respondida e a próxima pergunta continua no fim."""
    talk = await talk_as(client)
    data = await talk.say("quero fazer a entrevista", "ganho 8 mil, e quanto tá o dólar hoje?")
    assert data["state"] == "interview_employment" and "1 USD =" in data["message"]
    assert data["message"].endswith("desempregado?")


@pytest.mark.parametrize(
    "text",
    [
        "meu limite é baixo, quero aumentar",
        "meu limite e baixo, quero aumentar",
        "meu limite é 5 mil e quero aumentar",
        "quero aumentar meu limite, ganho 9 mil",
        "não quero aumentar, quero saber o dólar",
        "dólar e euro",
    ],
)
def test_the_reason_of_a_request_is_not_another_request(text: str) -> None:
    assert len(subjects_in(text)) < 2


def test_no_single_request_of_the_evals_is_split() -> None:
    """Achar um assunto onde não há é o erro caro, e estas frases têm um rótulo só."""
    names = ("intents.jsonl", "intents_en.jsonl", "pool_dev.jsonl")
    lines = [line for name in names for line in (EVALS / name).read_text("utf-8").splitlines()]
    texts = [json.loads(line)["text"] for line in lines if line.strip()]
    assert len(texts) > 300
    assert [text for text in texts if len(subjects_in(text)) > 1] == []
