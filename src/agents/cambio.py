"""Cotação de moedas: taxa de referência diária, sempre com a data de quem a publicou.

Os provedores gratuitos publicam uma vez por dia, então nada aqui se chama "tempo real". A
resposta carrega `as_of` (o instante do provedor, não o da nossa consulta) e `source`:

- live: acabou de vir do provedor;
- cached: consultada há poucos minutos;
- stale: o provedor caiu e esta é a última taxa real que tivemos;
- fallback: nunca houve taxa real neste processo, e vale a tabela de referência daqui.

Fora disso a resposta é "não consegui a cotação". O último recurso já foi devolver 1.0, e o
banco cotava o franco suíço a um real.
"""

import asyncio
import logging
import math
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Literal

import httpx

from src.config import get_settings
from src.i18n import t
from src.models.money import round_money
from src.models.schemas import ExchangeRateResponse
from src.utils import clock
from src.utils.exceptions import InvalidAmount, RateUnavailable, UnsupportedCurrency
from src.utils.formatting import format_currency, format_rate

logger = logging.getLogger(__name__)

RateSource = Literal["live", "cached", "stale", "fallback"]

SUPPORTED_CURRENCIES = (
    "BRL", "USD", "EUR", "GBP", "JPY", "ARS", "CNY", "CHF", "CAD", "AUD", "MXN",
)  # fmt: skip

# Consultado depois do `EXCHANGE_API_URL` da configuração.
BACKUP_API_URL = "https://open.er-api.com/v6/latest"

CACHE_TTL = timedelta(minutes=5)
# Com os dois provedores fora, cada pergunta esperava o tempo limite dos dois para só então
# responder com a última taxa. Depois de uma falha, a próxima consulta espera este intervalo.
RETRY_AFTER = timedelta(seconds=30)
# Folga para o relógio do provedor. Uma publicação no futuro é dado estragado.
CLOCK_SKEW = timedelta(days=1)
# Acima disto não é uma pergunta sobre câmbio, e a conta estouraria a precisão.
MAX_CONVERSION = Decimal(10) ** 12

# Tabela de referência para quando nenhum provedor respondeu desde que o processo subiu. A data
# é fixa e vai na resposta: carimbar estas taxas com "agora" era inventar cotação.
FALLBACK_AS_OF = datetime(2026, 1, 10, 12, tzinfo=UTC)
FALLBACK_RATES: dict[str, dict[str, float]] = {
    "USD": {"BRL": 5.38, "EUR": 0.92, "GBP": 0.79, "JPY": 150.0, "ARS": 1450.0},
    "EUR": {"BRL": 5.85, "USD": 1.09, "GBP": 0.86, "JPY": 163.0, "ARS": 1580.0},
    "BRL": {"USD": 0.186, "EUR": 0.171, "GBP": 0.147, "JPY": 27.9, "ARS": 270.0},
    "GBP": {"BRL": 6.80, "USD": 1.27, "EUR": 1.16, "JPY": 190.0, "ARS": 1840.0},
    "JPY": {"BRL": 0.036, "USD": 0.0067, "EUR": 0.0061, "GBP": 0.0053, "ARS": 9.67},
    "ARS": {
        "BRL": 0.0037,
        "USD": 0.00069,
        "EUR": 0.00063,
        "GBP": 0.00054,
        "JPY": 0.103,
    },
}


@dataclass(frozen=True)
class RateTable:
    """Todas as taxas de uma moeda, como o provedor publicou."""

    rates: dict[str, float]
    as_of: datetime
    fetched_at: datetime


@dataclass(frozen=True)
class Quote:
    rate: float
    as_of: datetime
    source: RateSource


def _positive_number(value: object) -> float | None:
    """`true` em JSON vira `True`, que em Python é o número 1: a cotação de um para um voltava."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    try:
        number = float(value)
    except OverflowError:
        return None
    return number if math.isfinite(number) and number > 0 else None


def _published_at(payload: dict) -> datetime | None:
    """Quando o provedor publicou a taxa. Cada um chama o campo de um jeito."""
    published = None
    try:
        for name in ("time_last_updated", "time_last_update_unix"):
            seconds = _positive_number(payload.get(name))
            if published is None and seconds is not None:
                published = datetime.fromtimestamp(seconds, UTC)
        if published is None:
            published = datetime.fromisoformat(str(payload.get("date")))
            if published.tzinfo is None:
                published = published.replace(tzinfo=UTC)
    except (ValueError, OverflowError, OSError):
        return None
    return published.astimezone(UTC) if published <= clock.now_utc() + CLOCK_SKEW else None


def _parse_table(payload: object, base: str) -> RateTable | None:
    """Aceita a resposta só se ela diz as taxas, de quando são e se são da moeda pedida."""
    if not isinstance(payload, dict) or not isinstance(payload.get("rates"), dict):
        return None
    if payload.get("base", payload.get("base_code", base)) != base:
        return None
    as_of = _published_at(payload)
    if as_of is None:
        return None
    parsed = {code: _positive_number(value) for code, value in payload["rates"].items()}
    rates = {code: rate for code, rate in parsed.items() if rate is not None}
    return RateTable(rates, as_of, clock.now_utc()) if rates else None


class ExchangeAgent:
    def __init__(self) -> None:
        self._settings = get_settings()
        # Por moeda de origem. A última boa nunca é descartada: na falta do provedor, uma taxa
        # real de ontem vale mais que uma constante escrita no código.
        self._tables: dict[str, RateTable] = {}
        self._inflight: dict[str, asyncio.Task[RateTable | None]] = {}
        self._failed_at: dict[str, datetime] = {}
        self._client: httpx.AsyncClient | None = None

    def _get_client(self) -> httpx.AsyncClient:
        # Cliente compartilhado: reaproveita conexoes TLS entre chamadas.
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                timeout=httpx.Timeout(self._settings.exchange_api_timeout_seconds)
            )
        return self._client

    async def aclose(self) -> None:
        """Fecha o cliente HTTP compartilhado (chamado no shutdown da API)."""
        if self._client is not None and not self._client.is_closed:
            await self._client.aclose()

    async def get_rate(
        self, from_currency: str, to_currency: str, amount: Decimal | None = None
    ) -> ExchangeRateResponse:
        """Taxa entre duas moedas e, com `amount`, o valor já convertido.

        Levanta `UnsupportedCurrency` para um código fora da lista e `RateUnavailable` quando
        não há taxa de verdade para responder.
        """
        for code in (from_currency, to_currency):
            if code not in SUPPORTED_CURRENCIES:
                raise UnsupportedCurrency(code=code[:3])
        if amount is not None and not (amount.is_finite() and 0 < amount <= MAX_CONVERSION):
            raise InvalidAmount()

        quote = await self._quote(from_currency, to_currency)
        converted = None if amount is None else round_money(amount * Decimal(str(quote.rate)))
        return ExchangeRateResponse(
            from_currency=from_currency,
            to_currency=to_currency,
            rate=quote.rate,
            timestamp=quote.as_of,
            as_of=quote.as_of,
            source=quote.source,
            amount=amount,
            converted=converted,
            message=self._format_message(from_currency, to_currency, quote, amount, converted),
        )

    async def _quote(self, from_currency: str, to_currency: str) -> Quote:
        if from_currency == to_currency:
            return Quote(1.0, clock.now_utc(), "live")

        known = self._tables.get(from_currency)
        if known and to_currency in known.rates and clock.now_utc() - known.fetched_at < CACHE_TTL:
            return Quote(known.rates[to_currency], known.as_of, "cached")

        fresh = await self._refresh(from_currency)
        if fresh and to_currency in fresh.rates:
            return Quote(fresh.rates[to_currency], fresh.as_of, "live")

        if known and to_currency in known.rates:
            logger.warning("Provedores fora: usando a ultima taxa de %s", from_currency)
            return Quote(known.rates[to_currency], known.as_of, "stale")

        reference = _reference_rate(from_currency, to_currency)
        if reference is None:
            raise RateUnavailable(from_currency=from_currency, to_currency=to_currency)
        logger.warning("Usando tabela de referencia para %s/%s", from_currency, to_currency)
        return Quote(reference, FALLBACK_AS_OF, "fallback")

    async def _refresh(self, base: str) -> RateTable | None:
        """Uma consulta por moeda de cada vez: quem chega durante ela espera o mesmo resultado."""
        failed_at = self._failed_at.get(base)
        if failed_at is not None and clock.now_utc() - failed_at < RETRY_AFTER:
            return None
        task = self._inflight.get(base)
        if task is None:
            task = asyncio.create_task(self._fetch_table(base))
            self._inflight[base] = task
            task.add_done_callback(lambda _: self._inflight.pop(base, None))
        # `shield`: o cliente que desistiu não cancela a consulta de quem ainda espera.
        return await asyncio.shield(task)

    async def _fetch_table(self, base: str) -> RateTable | None:
        for api_url in (self._settings.exchange_api_url, BACKUP_API_URL):
            try:
                response = await self._get_client().get(f"{api_url.rstrip('/')}/{base}")
                response.raise_for_status()
                table = _parse_table(response.json(), base)
            except (httpx.HTTPError, httpx.InvalidURL, ValueError) as exc:
                logger.warning("Provedor de cambio falhou (%s)", type(exc).__name__)
                continue
            if table is not None:
                self._tables[base] = table
                self._failed_at.pop(base, None)
                logger.info("Taxas de %s atualizadas (publicadas em %s)", base, table.as_of)
                return table
            logger.warning("Provedor de cambio respondeu sem taxas ou sem data")
        self._failed_at[base] = clock.now_utc()
        return None

    @staticmethod
    def _format_message(
        from_currency: str,
        to_currency: str,
        quote: Quote,
        amount: Decimal | None,
        converted: Decimal | None,
    ) -> str:
        rate = t(
            "exchange.rate",
            from_currency=from_currency,
            to_currency=to_currency,
            rate=format_rate(quote.rate),
            source=t(f"exchange.source_{quote.source}"),
        )
        if amount is None or converted is None:
            return rate
        conversion = t(
            "exchange.conversion",
            amount=format_currency(amount, from_currency),
            converted=format_currency(converted, to_currency),
        )
        return f"{conversion}\n{rate}"


def _reference_rate(from_currency: str, to_currency: str) -> float | None:
    direct = FALLBACK_RATES.get(from_currency, {}).get(to_currency)
    if direct is not None:
        return direct
    inverse = FALLBACK_RATES.get(to_currency, {}).get(from_currency)
    return 1 / inverse if inverse else None
