"""Cotação: a verdade sobre a taxa e sobre quando ela foi publicada, com o provedor caindo."""

import asyncio
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import httpx
import pytest
from httpx import AsyncClient

from src.agents.cambio import (
    CACHE_TTL,
    FALLBACK_AS_OF,
    SUPPORTED_CURRENCIES,
    ExchangeAgent,
)
from src.i18n import use_locale
from src.utils.exceptions import RateUnavailable, UnsupportedCurrency
from tests.credit_helpers import travel_to

NOW = datetime(2026, 12, 30, 15, tzinfo=UTC)
PUBLISHED = datetime(2026, 12, 30, 0, 0, 2, tzinfo=UTC)
GOOD = {"time_last_updated": 1_798_588_802, "rates": {"BRL": 5.38, "EUR": 0.92, "CHF": 0.85}}


class Provider:
    """O provedor de cotação, com o corpo da vez e a contagem de consultas."""

    def __init__(self, reply: object = GOOD) -> None:
        self.reply = reply
        self.urls: list[str] = []

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        self.urls.append(str(request.url))
        await asyncio.sleep(0)
        if isinstance(self.reply, Exception):
            raise self.reply
        if isinstance(self.reply, httpx.Response):
            return self.reply
        return httpx.Response(200, json=self.reply)


@pytest.fixture
def provider() -> Provider:
    return Provider()


@pytest.fixture
def agent(monkeypatch, provider) -> ExchangeAgent:
    travel_to(monkeypatch, NOW)
    exchange = ExchangeAgent()
    http = AsyncClient(transport=httpx.MockTransport(provider))
    monkeypatch.setattr(exchange, "_get_client", lambda: http)
    return exchange


async def test_date_is_the_one_the_provider_published(agent) -> None:
    """A resposta carimbava a hora da nossa consulta em uma taxa da madrugada."""
    rate = await agent.get_rate("USD", "BRL")
    assert (rate.rate, rate.source, rate.as_of) == (5.38, "live", PUBLISHED)


@pytest.mark.parametrize(
    ("dated", "expected"),
    [
        ({"time_last_update_unix": 1_798_588_802}, PUBLISHED),
        ({"date": "2026-12-30"}, datetime(2026, 12, 30, tzinfo=UTC)),
    ],
)
async def test_each_provider_names_the_date_its_own_way(agent, provider, dated, expected) -> None:
    provider.reply = {"rates": {"BRL": 5.38}, **dated}
    assert (await agent.get_rate("USD", "BRL")).as_of == expected


async def test_address_comes_from_the_settings(agent, provider) -> None:
    await agent.get_rate("USD", "BRL")
    assert provider.urls == [f"{agent._settings.exchange_api_url.rstrip('/')}/USD"]


async def test_cache_then_stale_while_the_provider_is_down(monkeypatch, agent, provider) -> None:
    await agent.get_rate("USD", "BRL")
    travel_to(monkeypatch, NOW + timedelta(minutes=1))
    assert (await agent.get_rate("USD", "BRL")).source == "cached"
    assert len(provider.urls) == 1

    provider.reply = httpx.ConnectError("sem rede")
    travel_to(monkeypatch, NOW + CACHE_TTL + timedelta(hours=20))
    stale = await agent.get_rate("USD", "BRL")
    assert (stale.source, stale.rate, stale.as_of) == ("stale", 5.38, PUBLISHED)

    provider.reply = GOOD
    assert (await agent.get_rate("USD", "BRL")).source == "live"


BROKEN = {
    "sem rede": httpx.ConnectError("sem rede"),
    "timeout": httpx.ReadTimeout("lento"),
    "erro 500": httpx.Response(500),
    "página de manutenção": httpx.Response(200, html="<html>manutenção</html>"),
    "lista": [],
    "sem taxas": {"time_last_updated": 1_798_588_802},
    "sem data": {"rates": {"BRL": 5.38}},
    "taxa zero": {"time_last_updated": 1_798_588_802, "rates": {"BRL": 0}},
    "taxa em texto": {"time_last_updated": 1_798_588_802, "rates": {"BRL": "5.38"}},
}


@pytest.mark.parametrize("reply", BROKEN.values(), ids=BROKEN.keys())
async def test_broken_provider_falls_back_with_an_honest_date(agent, provider, reply) -> None:
    provider.reply = reply
    rate = await agent.get_rate("USD", "BRL")
    assert (rate.source, rate.as_of) == ("fallback", FALLBACK_AS_OF)
    # Os dois provedores foram tentados antes de desistir.
    assert len(provider.urls) == 2


@pytest.mark.parametrize("code", [c for c in SUPPORTED_CURRENCIES if c != "BRL"])
async def test_no_currency_is_ever_quoted_at_one_to_one(agent, provider, code) -> None:
    """Com os provedores fora, CHF, CAD, AUD, MXN e CNY saíam a exatamente 1,00."""
    provider.reply = httpx.ConnectError("sem rede")
    try:
        rate = await agent.get_rate(code, "BRL")
    except RateUnavailable as error:
        for locale in ("pt-BR", "en"):
            with use_locale(locale):
                assert code in error.message and "{" not in error.message
        return
    assert rate.source == "fallback" and rate.rate != 1.0


async def test_unknown_code_is_refused(agent, provider) -> None:
    with pytest.raises(UnsupportedCurrency):
        await agent.get_rate("XYZ", "BRL")
    assert provider.urls == []


async def test_simultaneous_questions_make_one_request(agent, provider) -> None:
    rates = await asyncio.gather(*(agent.get_rate("USD", "BRL") for _ in range(20)))
    assert {rate.rate for rate in rates} == {5.38}
    assert len(provider.urls) == 1


@pytest.mark.parametrize(
    ("locale", "expected"),
    [("pt-BR", "100,00 USD = R$ 538,00"), ("en", "100.00 USD = R$ 538.00")],
)
async def test_converts_an_amount(agent, locale, expected) -> None:
    with use_locale(locale):
        rate = await agent.get_rate("USD", "BRL", Decimal(100))
    assert rate.converted == Decimal("538.00")
    assert rate.message.replace("\xa0", " ").startswith(expected)


@pytest.mark.parametrize("locale", ["pt-BR", "en"])
async def test_nothing_is_called_real_time(agent, provider, locale) -> None:
    with use_locale(locale):
        message = (await agent.get_rate("USD", "BRL")).message.lower()
    assert "tempo real" not in message and "real time" not in message


async def test_chat_says_when_there_is_no_rate(client, valid_token, monkeypatch) -> None:
    async def down(self, base):
        return None

    monkeypatch.setattr(ExchangeAgent, "_fetch_table", down)
    session_id = (await client.post("/unified/init")).json()["session_id"]
    for message in ("12345678909", "15/05/1990"):
        payload = {"session_id": session_id, "message": message}
        await client.post("/unified/chat", json=payload)
    payload = {"session_id": session_id, "message": "cotação do franco suíço"}
    answer = (await client.post("/unified/chat", json=payload)).json()
    assert "não consegui a cotação de chf" in answer["message"].lower()
