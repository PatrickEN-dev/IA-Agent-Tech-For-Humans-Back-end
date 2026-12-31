from datetime import UTC, date, datetime
from decimal import Decimal

from src.country import get_country
from src.i18n.catalog import Locale
from src.i18n.context import get_locale


def _localize_separators(text: str, locale: Locale | None) -> str:
    """Python escreve 15,000.00. Em portugues os dois separadores trocam de papel."""
    if (locale or get_locale()) == "en":
        return text
    return text.replace(",", "@").replace(".", ",").replace("@", ".")


def format_number(value: Decimal | float, locale: Locale | None = None) -> str:
    """Duas casas e os separadores do idioma, sem moeda: 15.000,00 ou 15,000.00."""
    return _localize_separators(f"{value:,.2f}", locale)


def format_count(value: int, locale: Locale | None = None) -> str:
    """Um número inteiro com o separador de milhar do idioma: 1.000 ou 1,000."""
    return _localize_separators(f"{value:,}", locale)


def format_money(value: Decimal | float, locale: Locale | None = None) -> str:
    """Valor na moeda da conta, no formato do idioma do turno.

    A moeda e do pais e os separadores sao do idioma: um brasileiro le R$ 15.000,00 ou R$ 15,000.00,
    e um americano, US$ 15.000,00 ou $15,000.00.
    """
    return f"{get_country().money_prefix[locale or get_locale()]}{format_number(value, locale)}"


def format_currency(value: Decimal, currency: str, locale: Locale | None = None) -> str:
    """Valor com o codigo da moeda: "100,00 USD". A moeda da conta sai com o simbolo de sempre."""
    if currency == get_country().currency:
        return format_money(value, locale)
    return f"{format_number(value, locale)} {currency}"


def format_rate(rate: float, locale: Locale | None = None) -> str:
    """Taxa de cambio legivel: 5,15 para taxas >= 1, quatro casas para fracoes (0,0360).

    Abaixo de um centesimo valem quatro algarismos: com casas fixas, um peso argentino a
    0,00069 dolar aparecia como 0,0007, e a conta do cliente nao batia com a nossa.
    """
    if rate >= 1:
        text = f"{rate:,.2f}"
    elif rate >= 0.01:
        text = f"{rate:.4f}"
    else:
        text = f"{Decimal(f'{rate:.4g}'):f}"
    return _localize_separators(text, locale)


# Escritos aqui, e nao tirados de `strftime("%b")`, que segue o idioma do servidor.
_ENGLISH_MONTHS = (
    "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
)  # fmt: skip


def format_date(value: date, locale: Locale | None = None) -> str:
    """30/12/2026 em portugues, 30 Dec 2026 em ingles e Dec 30, 2026 em uma conta americana.

    So com numeros, 10/01/2026 e janeiro em Londres e outubro em Nova York, e 30/12/2026 parece
    um erro para um americano. Com o mes escrito ninguem precisa saber de onde e o banco. A
    interface escreve a data dos cartoes do mesmo jeito.
    """
    locale = locale or get_locale()
    if locale != "en":
        return value.strftime("%d/%m/%Y")
    month = _ENGLISH_MONTHS[value.month - 1]
    if get_country().date_order(locale) == "mdy":
        return f"{month} {value.day}, {value.year}"
    return f"{value.day} {month} {value.year}"


def format_datetime_here(moment: datetime, locale: Locale | None = None) -> str:
    """Data e hora no fuso da conta: 17/09/2026 12:12 ou 17 Sep 2026, 12:12, no de Brasilia.

    Uma conta americana em ingles le 7:05 PM, porque 19:05 la e hora de quartel.
    """
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    local = moment.astimezone(get_country().time_zone)
    locale = locale or get_locale()
    if get_country().date_order(locale) == "mdy":
        half = "AM" if local.hour < 12 else "PM"
        return f"{format_date(local, locale)}, {local.hour % 12 or 12}:{local:%M} {half}"
    separator = ", " if locale == "en" else " "
    return f"{format_date(local, locale)}{separator}{local:%H:%M}"
