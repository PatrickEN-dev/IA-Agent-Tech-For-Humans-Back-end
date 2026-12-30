"""As leituras de `src.nlu` reduzidas a um valor simples, para uma tabela de frases caber em um teste."""

from src.nlu.amounts import extract_amount
from src.nlu.dates import find_dates
from src.nlu.fields import extract_boolean, extract_cpf, extract_currencies, extract_debts


def money_in(text: str) -> float | None:
    amount = extract_amount(text)
    return None if amount is None or amount.kind == "percent" else float(amount.value)


def currencies_in(text: str) -> list[str]:
    return list(extract_currencies(text).codes)


def cpf_in(text: str) -> str | None:
    match = extract_cpf(text)
    return match.value if match else None


def yes_or_no(text: str) -> bool | None:
    """Uma frase sobre dívidas pode negar ("sem dívidas"), nunca confirmar."""
    answer = extract_boolean(text)
    return False if answer is None and extract_debts(text) is False else answer


def date_in(text: str) -> tuple[int, int, int] | None:
    """(dia, mês, ano) da primeira data que existe ou, se nenhuma existe, da primeira escrita."""
    dates = find_dates(text)
    if not dates:
        return None
    parts = next((parts for parts in dates if parts.as_date()), dates[0])
    return parts.day, parts.month, parts.year
