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
    """30/12/2026 em portugues e 30 Dec 2026 em ingles.

    So com numeros, 10/01/2026 e janeiro em Londres e outubro em Nova York, e 30/12/2026 parece
    um erro para um americano. Com o mes escrito ninguem precisa saber de onde e o banco. A
    interface escreve a data dos cartoes do mesmo jeito.
    """
    if (locale or get_locale()) == "en":
        return f"{value.day} {_ENGLISH_MONTHS[value.month - 1]} {value.year}"
    return value.strftime("%d/%m/%Y")


def format_datetime_brt(moment: datetime, locale: Locale | None = None) -> str:
    """Data e hora no horario de Brasilia: 17/09/2026 12:12, ou 17 Sep 2026, 12:12."""
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    local = moment.astimezone(BRAZIL_TZ)
    separator = ", " if (locale or get_locale()) == "en" else " "
    return f"{format_date(local, locale)}{separator}{local:%H:%M}"
