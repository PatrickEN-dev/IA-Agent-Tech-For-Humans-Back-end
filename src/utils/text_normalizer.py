"""Compatibilidade: a normalização mora em `src.nlu.text`, as datas em `src.nlu.dates`.

Código novo importa de `src.nlu`. O que está aqui mantém as assinaturas antigas (tuplas,
texto cru) para quem ainda depende delas.
"""

import re

from src.nlu.dates import find_dates
from src.nlu.fields import extract_boolean, extract_cpf, extract_debts
from src.nlu.text import (
    contains_any,
    contains_word,
    count_digits,
    has_digits,
    normalize_text,
    remove_accents,
)

__all__ = [
    "contains_any",
    "contains_word",
    "count_digits",
    "extract_cpf_from_text",
    "has_digits",
    "normalize_cpf",
    "normalize_text",
    "parse_boolean_response",
    "parse_date_from_text",
    "remove_accents",
]


def normalize_cpf(cpf: str) -> str:
    """Remove pontuacao de um CPF ja informado como tal ("123.456.789-01")."""
    return re.sub(r"\D", "", cpf)


def extract_cpf_from_text(text: str) -> str | None:
    match = extract_cpf(text)
    return match.value if match else None


def parse_boolean_response(text: str) -> bool | None:
    """Sim ou não. Uma frase sobre dívidas pode negar ("sem dívidas"), nunca confirmar.

    O orquestrador usa esta função para gravar o perfil: "tenho um empréstimo, faltou
    isso" é uma correção, e contar como "sim" gravava o resumo errado.
    """
    answer = extract_boolean(text)
    if answer is None and extract_debts(text) is False:
        return False
    return answer


def parse_date_from_text(text: str) -> tuple[int, int, int] | None:
    """(dia, mês, ano) da primeira data que existe; se nenhuma existe, da primeira escrita.

    Quem chama diferencia "não entendi" de "essa data não existe" (31/02).
    """
    dates = find_dates(text)
    if not dates:
        return None
    parts = next((parts for parts in dates if parts.as_date()), dates[0])
    return parts.day, parts.month, parts.year
