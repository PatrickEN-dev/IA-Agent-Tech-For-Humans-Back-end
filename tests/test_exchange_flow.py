"""O fluxo de câmbio, com as frases que falhavam, nos dois idiomas.

Provedor de mentira: 1 USD = 5,00 BRL = 0,90 EUR = 0,80 GBP = 1,40 CAD = 1400 ARS = 18 MXN.
"""

import httpx
import pytest
from httpx import AsyncClient

from src.agents.cambio import ExchangeAgent
from src.api.services import exchange_agent
from tests.test_conversation_ux import authenticate, say


async def ask(client: AsyncClient, *messages: str) -> dict:
    session_id = await authenticate(client)
    for message in messages:
        data = await say(client, session_id, message)
    return data


@pytest.fixture
def provider_down(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503)

    monkeypatch.setattr(
        ExchangeAgent,
        "_get_client",
        lambda self: AsyncClient(transport=httpx.MockTransport(refuse)),
    )
    monkeypatch.setattr(exchange_agent, "_tables", {})
    monkeypatch.setattr(exchange_agent, "_failed_at", {})


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("quanto é 100 dólares em reais?", ["100,00 USD = R$ 500,00", "1 USD = 5,00 BRL"]),
        ("quanto da 500 reais em euro", ["R$ 500,00 = 90,00 EUR", "1 BRL = 0,1800 EUR"]),
        ("quanto tá o dólar e o euro?", ["1 USD = 5,00 BRL", "1 EUR = 5,56 BRL"]),
        ("100 dólares e 50 euros", ["100,00 USD = R$ 500,00", "50,00 EUR = R$ 277,78"]),
        ("cotação do dólar canadense", ["1 CAD = 3,57 BRL"]),
        ("dólar para euro", ["1 USD = 0,9000 EUR"]),
        ("how much is 100 dollars in reais?", ["100.00 USD = R$ 500.00", "1 USD = 5.00 BRL"]),
        ("how much is 500 reais in euros?", ["R$ 500.00 = 90.00 EUR"]),
        ("what's the dollar and the euro at?", ["1 USD = 5.00 BRL", "1 EUR = 5.56 BRL"]),
        ("exchange rate for the canadian dollar", ["1 CAD = 3.57 BRL"]),
        ("exchange rate in real time for the euro", ["1 EUR = 5.56 BRL"]),
        ("exchange rate dollars to reais", ["1 USD = 5.00 BRL"]),
        ("dollar to real", ["1 USD = 5.00 BRL"]),
    ],
)
async def test_one_message_is_enough(client, message: str, expected: list[str]) -> None:
    data = await ask(client, message)
    for text in expected:
        assert text in data["message"], data["message"]
    assert data["state"] == "authenticated"
    assert data["pending_offer"] == {"intent": "exchange_rate"}
    assert data["expects"] == "yes_no"


async def test_two_currencies_joined_by_and_are_not_a_pair(client) -> None:
    data = await ask(client, "quanto tá o dólar e o euro?")
    assert "USD = 0," not in data["message"]


@pytest.mark.parametrize(
    ("answer", "code"),
    [("pounds", "GBP"), ("dollars", "USD"), ("Argentine peso", "ARS"), ("mexican peso", "MXN"),
     ("libra", "GBP"), ("franco suíço", "CHF")],
)  # fmt: skip
async def test_answer_to_which_currency(client, answer: str, code: str) -> None:
    session_id = await authenticate(client)
    asked = await say(client, session_id, "exchange rate")
    assert (asked["state"], asked["expects"]) == ("exchange_from", "currency")
    assert f"1 {code} = " in (await say(client, session_id, answer))["message"]


@pytest.mark.parametrize(
    ("messages", "expected"),
    [
        (["500 reais"], None),
        (["câmbio", "500 reais", "euro"], "R$ 500,00 = 90,00 EUR"),
        (["câmbio", "100", "dólar"], "100,00 USD = R$ 500,00"),
        (["cotação do real", "euro"], "1 BRL = 0,1800 EUR"),
        (["exchange rate", "500 reais", "to pounds"], "R$ 500.00 = 80.00 GBP"),
    ],
)
async def test_an_amount_survives_the_missing_currency(client, messages, expected) -> None:
    data = await ask(client, *messages)
    # "500 reais" solto não é um pedido de câmbio.
    assert expected is None or expected in data["message"], data["message"]


@pytest.mark.parametrize(
    ("messages", "expected"),
    [
        (["100 dólares em reais", "e em euro?"], "100,00 USD = 90,00 EUR"),
        (["100 dólares em reais", "e o euro?"], "100,00 EUR = R$ 555,56"),
        (["100 dólares em reais", "e se fossem 300?"], "300,00 USD = R$ 1.500,00"),
        (["500 reais em euro", "e em dólar?"], "R$ 500,00 = 100,00 USD"),
        (["100 dollars in reais", "and in pounds?"], "100.00 USD = 80.00 GBP"),
        (["100 dollars in reais", "what about 300?"], "300.00 USD = R$ 1,500.00"),
        (["500 reais in euros", "and in dollars?"], "R$ 500.00 = 100.00 USD"),
    ],
)
async def test_follow_up_keeps_the_rest_of_the_question(client, messages, expected) -> None:
    data = await ask(client, *messages)
    assert expected in data["message"], data["message"]


@pytest.mark.parametrize("question", ["cotação do dólar", "dollar rate", "dólar"])
async def test_a_new_question_does_not_inherit_the_previous_one(client, question: str) -> None:
    data = await ask(client, "500 reais em euro", question)
    assert data["message"].startswith("1 USD = 5")


@pytest.mark.parametrize("accept", ["sim", "quero", "yes", "sure"])
async def test_yes_after_a_rate_asks_which_currency(client, accept: str) -> None:
    data = await ask(client, "cotação do dólar", accept)
    assert (data["state"], data["expects"]) == ("exchange_from", "currency")


@pytest.mark.parametrize(
    ("messages", "expected"),
    [
        (["peso", "o argentino"], "1 ARS = 0,003571 BRL"),
        (["quanto é 100 pesos?", "mexicano"], "100,00 MXN = R$ 27,78"),
        (["how much is 100 pesos?", "the Mexican one"], "100.00 MXN = R$ 27.78"),
    ],
)
async def test_a_bare_peso_is_asked_and_not_guessed(client, messages, expected) -> None:
    session_id = await authenticate(client)
    asked = await say(client, session_id, messages[0])
    assert "ARS" in asked["message"] and "MXN" in asked["message"] and " = " not in asked["message"]
    assert expected in (await say(client, session_id, messages[1]))["message"]


@pytest.mark.parametrize(
    ("message", "says"),
    [("quanto está o bitcoin em reais?", "ainda não trabalho"), ("bitcoin rate", "don't work with")],
)
async def test_currency_we_do_not_serve(client, message: str, says: str) -> None:
    data = await ask(client, message)
    assert says in data["message"] and " = " not in data["message"]
    assert data["state"] == "exchange_from"


@pytest.mark.parametrize(
    ("message", "says"),
    [
        ("cotação do franco suíço", "Não consegui a cotação de CHF"),
        ("cotação do yuan", "Não consegui a cotação de CNY"),
        ("cotação do dólar canadense", "Não consegui a cotação de CAD"),
        ("cotação do dólar australiano", "Não consegui a cotação de AUD"),
        ("swiss franc rate", "couldn't get the rate from CHF"),
        ("canadian dollar rate", "couldn't get the rate from CAD"),
    ],
)
async def test_no_rate_is_said_and_never_invented(client, provider_down, message, says) -> None:
    data = await ask(client, message)
    assert says in data["message"] and "1,00" not in data["message"] and "1.00" not in data["message"]
    assert data["pending_offer"] is None and data["state"] == "authenticated"


async def test_one_missing_rate_does_not_hide_the_others(client, provider_down) -> None:
    message = (await ask(client, "dólar e franco suíço"))["message"]
    assert "1 USD = " in message and "valor aproximado" in message
    assert "Não consegui a cotação de CHF" in message


async def test_rate_shows_when_the_provider_published_it(client) -> None:
    data = await ask(client, "cotação do dólar")
    # 1798588802 é o instante do provedor de mentira, não o da consulta.
    assert "Publicada em: 29/12/2026 21:00 (Brasília)" in data["message"]
    assert "tempo real" not in data["message"]
    lookup = next(step for step in data["trace"]["steps"] if step["kind"] == "tool")
    assert "USD/BRL" in lookup["detail"] and "publicada há" in lookup["detail"]


@pytest.mark.parametrize("message", ["-100 dólares em reais", "0 dólares em reais"])
async def test_impossible_amount_is_refused(client, message: str) -> None:
    data = await ask(client, message)
    assert "maior que zero" in data["message"] and data["state"] == "authenticated"


@pytest.mark.parametrize("message", ["qual meu limite em reais?", "what is my limit in reais?"])
async def test_another_subject_that_names_a_currency_leaves_the_flow(client, message) -> None:
    data = await ask(client, "câmbio", message)
    assert data["current_agent"] == "credit" and data["state"] == "authenticated"


@pytest.mark.parametrize(
    ("message", "says"),
    [
        ("vocês vendem dólar?", "Não compro nem vendo moeda"),
        ("quero comprar 100 dólares", "Não compro nem vendo moeda"),
        ("can I buy euros here?", "I don't buy or sell currency"),
        ("o dólar vai subir?", "Não faço previsão"),
        ("will the dollar go up?", "I don't forecast"),
    ],
)
async def test_what_we_do_not_do_is_said_with_the_rate(client, message: str, says: str) -> None:
    """Só a cotação, sem uma palavra, parecia o começo de uma compra ou um conselho."""
    data = await ask(client, message)
    assert data["message"].startswith(says) and "BRL" in data["message"]


async def test_a_plain_question_has_no_warning(client) -> None:
    assert (await ask(client, "quanto tá o dólar?"))["message"].startswith("1 USD")
