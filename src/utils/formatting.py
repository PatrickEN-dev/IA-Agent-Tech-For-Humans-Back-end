from datetime import UTC, date, datetime
from decimal import Decimal

from src.i18n.catalog import Locale
from src.i18n.context import get_locale
from src.utils.clock import BRAZIL_TZ


def _localize_separators(text: str, locale: Locale | None) -> str:
    """Python escreve 15,000.00. Em portugues os dois separadores trocam de papel."""
    if (locale or get_locale()) == "en":
        return text
    return text.replace(",", "@").replace(".", ",").replace("@", ".")


def format_brl(value: Decimal | float, locale: Locale | None = None) -> str:
    """Valor em reais no formato do idioma do turno: R$ 15.000,00 ou R$ 15,000.00.

    A moeda continua sendo o real nos dois idiomas; so os separadores mudam.
    """
    return f"R$ {_localize_separators(f'{value:,.2f}', locale)}"


def format_currency(value: Decimal, currency: str, locale: Locale | None = None) -> str:
    """Valor com o codigo da moeda: "100,00 USD". O real mantem o "R$" de sempre."""
    if currency == "BRL":
        return format_brl(value, locale)
    return f"{_localize_separators(f'{value:,.2f}', locale)} {currency}"


def format_rate(rate: float, locale: Locale | None = None) -> str:
    """Taxa de cambio legivel: 5,15 para taxas >= 1, quatro casas para fracoes (0,0360)."""
    text = f"{rate:,.2f}" if rate >= 1 else f"{rate:.4f}"
    return _localize_separators(text, locale)


def format_date(value: date) -> str:
    """DD/MM/AAAA nos dois idiomas.

    O ingles nao vira MM/DD de proposito: o cliente digita a data nesse mesmo formato no
    campo ao lado, e 05/06 com dois significados na mesma tela e pior que o estranhamento.
    """
    return value.strftime("%d/%m/%Y")


def format_datetime_brt(moment: datetime) -> str:
    """Data e hora no horario de Brasilia: 17/09/2026 12:12."""
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.astimezone(BRAZIL_TZ).strftime("%d/%m/%Y %H:%M")
