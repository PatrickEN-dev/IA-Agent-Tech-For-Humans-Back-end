"""Compatibilidade: a leitura de valores mora em `src.nlu`.

Estas funções mantêm as assinaturas antigas (float, lista de códigos) para quem ainda as
importa. Código novo usa `src.nlu.amounts` e `src.nlu.fields`, que devolvem também moeda,
período e o motivo de não haver resposta.
"""

from src.nlu.amounts import extract_amount
from src.nlu.fields import extract_currencies, extract_dependents, extract_employment
from src.nlu.lexicon import EmploymentType

__all__ = [
    "EmploymentType",
    "extract_currency_code",
    "extract_currency_codes",
    "extract_employment_type",
    "extract_integer",
    "extract_monetary_value",
]

extract_employment_type = extract_employment
extract_integer = extract_dependents


def extract_monetary_value(text: str) -> float | None:
    amount = extract_amount(text or "")
    if amount is None or amount.kind == "percent":
        return None
    return float(amount.value)


def extract_currency_codes(text: str) -> list[str]:
    return list(extract_currencies(text or "").codes)


def extract_currency_code(text: str) -> str | None:
    codes = extract_currency_codes(text)
    return codes[0] if codes else None
