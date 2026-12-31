"""Datas escritas à mão, nos dois idiomas.

A ordem numérica é dia/mês/ano, também em inglês, a não ser quando a pergunta pediu o mês primeiro
(`order="mdy"`), o que só uma conta americana faz. Quem chama informa a ordem da pergunta, e nunca a
da resposta. A data de nascimento é um fator de login: se 05/06/1990 mudasse de sentido com o idioma
da tela, a conta criada em português deixaria de abrir em inglês, e aceitar as duas ordens daria dois
palpites por tentativa a quem está adivinhando. O que existe no lugar disso é `ambiguous`: quando os
dois números cabem em um mês, a conversa lê a data de volta com o mês por extenso.

A única exceção não é ambígua: em 05/15/1990 o 15 não pode ser mês, em nenhuma das duas ordens.
"""

import re
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date

from src.country import DateOrder, get_country
from src.nlu.lexicon import MONTHS
from src.nlu.text import fold

# Dois dígitos: 31 a 99 são 1900, 00 a 30 são 2000.
_SHORT_YEAR_PIVOT = 30
_PLAUSIBLE_YEARS = range(1900, 2101)

_MONTH_NAMES = "|".join(sorted(MONTHS, key=len, reverse=True))
_DAY = r"(?P<day>\d{1,2})(?:st|nd|rd|th|[ºª°o])?|(?P<first>primeiro|first)"
# "Jan 2nd '91": o apóstrofo é do século que ficou de fora.
_YEAR = r"'?(?P<year>\d{4}|\d{2})(?!\d)"
_GLUE = r"[\s,./\-]*(?:(?:de|do|of|the)\s+)?"

_ISO = re.compile(r"(?<!\d)(?P<year>\d{4})\s?[-/.]\s?(?P<b>\d{1,2})\s?[-/.]\s?(?P<a>\d{1,2})(?!\d)")
_NUMERIC = re.compile(
    rf"(?<![\d/])(?P<a>\d{{1,2}})\s?[/\-.]\s?(?P<b>\d{{1,2}})\s?[/\-.]\s?{_YEAR}"
)
_SPACED = re.compile(r"(?<!\d)(?P<a>\d{1,2}) (?P<b>\d{1,2}) (?P<year>(?:19|20)\d{2})(?!\d)")
_COMPACT = re.compile(r"(?<!\d)(?P<digits>\d{8})(?!\d)")
# "AG12101985" é um Customer ID, embora os oito dígitos também sejam um dia.
_LETTERS_OF_AN_ID = re.compile(r"(?<!\w)ag[\s-]?$")
_DAY_FIRST = re.compile(
    rf"(?<!\w)(?:{_DAY}){_GLUE}(?P<month>{_MONTH_NAMES})(?![a-z]){_GLUE}{_YEAR}"
)
_MONTH_FIRST = re.compile(
    rf"(?<!\w)(?P<month>{_MONTH_NAMES})\.?\s+(?:the\s+)?(?:{_DAY})[\s,]+(?:of\s+)?{_YEAR}"
)

# Sem ano não dá para montar uma data, mas ainda dá para saber que não é dinheiro.
_WITHOUT_YEAR = re.compile(
    rf"(?<!\w)\d{{1,2}}(?:st|nd|rd|th|[ºª°])?\s+(?:de|of)\s+(?:{_MONTH_NAMES})(?![a-z])"
    r"|(?<![\d/])\d{1,2}/\d{1,2}(?![\d/])"
    r"|(?<!\w)(?:no dia|todo dia|dia)\s+\d{1,2}(?![\d.,]*\d)(?!\s?(?:k|mil|reais)\b)"
    r"|(?<!\w)(?:on the|the)\s+\d{1,2}(?:st|nd|rd|th)(?!\w)"
)


@dataclass(frozen=True)
class DateMatch:
    value: date
    # Dia e mês trocáveis (05/06): ler de volta com o nome do mês antes de gravar.
    ambiguous: bool


@dataclass(frozen=True)
class DateParts:
    """O que foi escrito, existindo ou não no calendário (31/02 tem partes, não tem data)."""

    day: int
    month: int
    year: int
    ambiguous: bool
    start: int
    end: int

    def as_date(self) -> date | None:
        try:
            return date(self.year, self.month, self.day)
        except ValueError:
            return None


def _full_year(raw: str) -> int:
    year = int(raw)
    if len(raw) == 2:
        return year + (1900 if year > _SHORT_YEAR_PIVOT else 2000)
    return year


def _day_and_month(first: int, second: int, order: DateOrder) -> tuple[int, int, bool]:
    day, month = (second, first) if order == "mdy" else (first, second)
    if month > 12 >= day:
        return month, day, False
    return day, month, day <= 12 and month <= 12 and day != month


def _from_compact(digits: str, order: DateOrder) -> tuple[int, int, int, bool] | None:
    """15051990 ou 19900515. Fora de um ano plausível é um número qualquer."""
    day, month, ambiguous = _day_and_month(int(digits[:2]), int(digits[2:4]), order)
    for candidate in (
        (day, month, int(digits[4:]), ambiguous),
        (int(digits[6:]), int(digits[4:6]), int(digits[:4]), False),
    ):
        d, m, y, _ = candidate
        if y in _PLAUSIBLE_YEARS and 1 <= m <= 12 and 1 <= d <= 31:
            return candidate
    return None


def _belongs_to_an_id(folded: str, start: int) -> bool:
    if get_country().document_kind != "customer_id":
        return False
    return _LETTERS_OF_AN_ID.search(folded[max(0, start - 4) : start]) is not None


def _scan(folded: str, order: DateOrder) -> Iterator[DateParts]:
    for match in _ISO.finditer(folded):
        yield DateParts(
            int(match["a"]), int(match["b"]), int(match["year"]), False, *match.span()
        )
    for pattern in (_NUMERIC, _SPACED):
        for match in pattern.finditer(folded):
            day, month, ambiguous = _day_and_month(int(match["a"]), int(match["b"]), order)
            yield DateParts(day, month, _full_year(match["year"]), ambiguous, *match.span())
    for pattern in (_DAY_FIRST, _MONTH_FIRST):
        for match in pattern.finditer(folded):
            day = 1 if match["first"] else int(match["day"])
            yield DateParts(
                day, MONTHS[match["month"]], _full_year(match["year"]), False, *match.span()
            )
    for match in _COMPACT.finditer(folded):
        parts = _from_compact(match["digits"], order)
        if parts and not _belongs_to_an_id(folded, match.start()):
            yield DateParts(*parts, *match.span())


def find_dates(text: str, order: DateOrder = "dmy") -> list[DateParts]:
    """Datas completas do texto, na ordem em que aparecem, sem sobreposição."""
    found: list[DateParts] = []
    for parts in _scan(fold(text), order):
        if all(parts.end <= other.start or parts.start >= other.end for other in found):
            found.append(parts)
    return sorted(found, key=lambda parts: parts.start)


def extract_date(text: str, order: DateOrder = "dmy") -> DateMatch | None:
    """Primeira data que existe no calendário.

    Devolve `None` tanto para "não há data" quanto para "31/02/1990"; quem precisa
    distinguir os dois casos usa `find_dates`.
    """
    for parts in find_dates(text, order):
        if value := parts.as_date():
            return DateMatch(value, parts.ambiguous)
    return None


def date_spans(text: str) -> list[tuple[int, int]]:
    """Trechos de `fold(text)` que são data, com ou sem ano."""
    spans = [(parts.start, parts.end) for parts in find_dates(text)]
    spans.extend(match.span() for match in _WITHOUT_YEAR.finditer(fold(text)))
    return spans
