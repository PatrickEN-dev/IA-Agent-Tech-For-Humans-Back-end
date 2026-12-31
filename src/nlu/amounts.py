"""Valores em dinheiro escritos por gente, em português e inglês.

O extrator anterior era uma cascata de expressões regulares em que a primeira que casasse
ganhava: "vinte e cinco mil" virava 5.000, "$10,000" virava 10 e "1.000.000" virava 1.000,
e o valor errado era aprovado. Este módulo lê o número inteiro ou não lê nada:

1. marca os trechos que têm algarismos mas não são dinheiro (datas, CPF, telefone, idade,
   protocolo, endereço, score);
2. monta cada número com uma gramática só, que mistura algarismos e palavras
   ("15 mil e quinhentos", "two and a half thousand");
3. decide separadores pela forma, nunca pelo idioma: o último separador é o decimal,
   separador repetido é milhar, um separador seguido de três dígitos é milhar;
4. olha em volta do número para achar moeda, período e se é um valor ou uma diferença.

Convenção para quem consome: em `delta` e `percent` o sinal já vem no valor. O novo limite
é `atual + value` ou `atual * (1 + value / 100)`, tanto para aumentar quanto para reduzir.
"""

import re
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Literal, NamedTuple, cast

from src.config import get_settings
from src.country import get_country
from src.nlu import lexicon
from src.nlu.dates import date_spans
from src.nlu.text import compose, fold

# "two_weeks", "half_month" e "hour" só saem de uma conta em que `lexicon.Dialect` os conhece.
Period = Literal["month", "year", "week", "day", "two_weeks", "half_month", "hour"]
Kind = Literal["absolute", "delta", "percent"]


@dataclass(frozen=True)
class Amount:
    value: Decimal
    # Código da moeda citada, "BRL" para R$/reais, `None` quando o cliente não disse.
    # "$" sozinho fica `None` em uma conta em reais, onde ele não nomeia moeda. Em uma em dólares
    # é "USD".
    currency: str | None
    period: Period | None
    kind: Kind
    text: str


@dataclass(frozen=True)
class LocatedAmount:
    amount: Amount
    start: int
    end: int


@dataclass(frozen=True)
class Scan:
    found: tuple[LocatedAmount, ...]
    # Há um número que parece dinheiro mas não tem leitura única ("1.2.3", "1.500 mil",
    # "50 por hora"). Quem precisa de UM valor deve perguntar de novo.
    unclear: bool


# ------------------------------------------------------------------ algarismos


def parse_numeral(raw: str, multiplier: int | None = None) -> Decimal | None:
    """Lê "1.234.567,89", "15,000.00" ou "2.5" pela forma. `None` se não houver leitura única.

    >>> parse_numeral("1.500"), parse_numeral("1,500"), parse_numeral("1,5")
    (Decimal('1500'), Decimal('1500'), Decimal('1.5'))
    """
    raw = raw.replace(" ", "").replace("'", "")
    separators = re.findall(r"[.,]", raw)
    if not separators:
        return Decimal(raw)

    head, *rest = re.split(r"[.,]", raw)
    grouped = len(head) <= 3 and all(len(group) == 3 for group in rest[:-1])
    last = rest[-1]

    if len(set(separators)) == 2:
        # Os dois presentes: o último é o decimal. Três casas decimais não são dinheiro.
        if separators.count(separators[-1]) > 1 or not grouped or len(last) > 2:
            return None
        return Decimal(f"{head}{''.join(rest[:-1])}.{last}")

    if len(separators) > 1:
        return Decimal(head + "".join(rest)) if grouped and len(last) == 3 else None

    if len(last) < 3 or (multiplier or 0) > 1_000:
        return Decimal(f"{head}.{last}")
    if len(last) > 3:
        # "10.0000" é um dedo a mais em 10.000, não dez reais.
        return None
    if multiplier:
        # "1.500 mil" é 1.500 ou 1,5 milhão? Os dois usos existem.
        return None
    if set(head) == {"0"}:
        return Decimal(f"0.{last}")
    return Decimal(head + last) if len(head) <= 3 else None


# ------------------------------------------------------------------ o que não é dinheiro

_MONEY_MARK = r"\s?(?:k|mil|thousand|grand|mi|milhao|milhoes|million|reais|dollars?|dolar\w*|euros?|%)\b"
_NOT_MONEY_AFTER = rf"(?![\d./\-]*\d)(?!{_MONEY_MARK})"
_FILLER = r"(?:\s*(?:is|e|era|was|numero|number|n|no|o|a|the|com|em|:|#|[ºª°.]))*"

_NOT_MONEY = [
    re.compile(pattern)
    for pattern in (
        r"(?<!\d)\d{3}[. ]?\d{3}[. ]?\d{3}[-. ]?\d{2}(?!\d)",  # CPF
        r"(?<!\d)\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2}(?!\d)",  # CNPJ
        r"(?<!\d)\d{5}-\d{3}(?!\d)",  # CEP
        r"(?:\+?\d{2}\s?)?\(\d{2}\)\s?\d{4,5}[-\s]?\d{4}(?!\d)",  # telefone
        r"(?<!\d)(?:\+?\d{2}\s)?\d{2}\s9?\d{4}[-\s]\d{4}(?!\d)",
        r"(?<!\d)9\d{4}-\d{4}(?!\d)",
        r"(?<!\d)\(?\d{3}\)?[-\s]\d{3}-\d{4}(?!\d)",
        r"(?<!\d)\d{10,}(?!\d)",
        r"(?<!\d)\d{1,2}:\d{2}(?!\d)",  # hora
        r"(?<!\d)\d{1,2}h(?:\d{2})?(?!\w)",
        r"(?<!\d)\d{1,2}\s?(?:am|pm|a\.m|p\.m)(?!\w)",
        r"(?<!\w)\d+(?:st|nd|rd|th|[ºª°]|a(?=\s(?:via|vez)))(?!\w)",  # ordinal
        rf"#\s?\d+|(?<!\w)n[º°]\s*\d+|(?<!\w)(?:numero|number)\s+\d+{_NOT_MONEY_AFTER}",
        rf"(?<!\w)(?:{lexicon.ID_LABELS}){_FILLER}\s*\d[\d.\-/ ]*{_NOT_MONEY_AFTER}",
        r"(?<!\w)(?:conta|account)\s+\d{3,}-?\d?(?!\w)",
        # Endereço: "rua das Flores, 120" e "123 Main Street"
        rf"(?<!\w)(?:{lexicon.STREET_WORDS})\s+[a-z .]{{2,40}}?,?\s*\d{{1,5}}{_NOT_MONEY_AFTER}",
        r"(?<!\d)\d{1,5}\s+(?!(?:on|in|for|my|the|a|of|to|na|no|da|do)\s)(?:[a-z]+\s){1,2}"
        r"(?:street|st|avenue|ave|road|rd|boulevard|blvd)(?!\w)",
        rf"(?<!\w)live at\s+\d{{1,5}}{_NOT_MONEY_AFTER}",
        # Score não é valor de limite
        r"(?<!\w)(?:e?scores?|pontuacao|credit rating)(?:\s*(?:e|is|of|de|at|was|era|esta|em|to|from|para|pra|ja|atual|hoje|agora|now"
        r"|around|about|above|below|acima|abaixo|foi|subiu|caiu|passou|went|goes|up|down|dropped"
        rf"|rose|:|=))*\s*\d{{1,4}}(?:\s+(?:to|para|pra|a)\s+\d{{1,4}})?{_NOT_MONEY_AFTER}",
        r"(?<!\w)\d{1,4}\s+(?:(?:de|e|is|um|a|an|bom|good|bad|great|high|low)\s+){0,3}e?score(?!\w)",
        # Idade
        r"(?<!\w)(?:i'?m|i am|aged?|age is|age:|turned|turning|idade(?: e| de|:)?)\s+\d{1,3}"
        rf"(?!\d){_NOT_MONEY_AFTER}",
        # Ano: "desde 2019". Centenas redondas ficam de fora ("aumentar em 2000").
        r"(?<!\w)(?:em|in|since|desde|ano|ano de|year)\s+(?:19|20)(?!00)\d{2}"
        rf"{_NOT_MONEY_AFTER}",
        r"(?<!\w)(?:nasci|nascid[oa]|born)\s+(?:em|in|de)\s+[a-z\d ]{3,40}",
        rf"(?<!\w)(?:mil|a thousand)\s+(?:{lexicon.IDIOM_AFTER_THOUSAND})(?!\w)",
    )
]


_NOT_MONEY_HERE = {
    code: lexicon.alternatives(words.not_money) for code, words in lexicon.DIALECTS.items()
}
_NO_SINGLE_VALUE = {
    code: lexicon.alternatives(words.no_single_value) for code, words in lexicon.DIALECTS.items()
}


def _blocked_spans(text: str, folded: str) -> list[tuple[int, int]]:
    country = get_country().code
    spans = date_spans(text)
    for pattern in (*_NOT_MONEY, _NOT_MONEY_HERE[country], _NO_SINGLE_VALUE[country]):
        spans.extend(match.span() for match in pattern.finditer(folded))
    return spans


# ------------------------------------------------------------------ gramática de números


class _Token(NamedTuple):
    kind: Literal["number", "word", "symbol"]
    text: str
    start: int
    end: int


_TOKEN = re.compile(
    r"(?P<number>\d{1,3}(?:[ ']\d{3})+(?:[.,]\d{1,2})?(?![\d.,]*\d)|\d+(?:[.,]\d+)*)"
    r"|(?P<word>[^\W\d_]+)|(?P<symbol>[^\s\w])"
)


class _Number(NamedTuple):
    value: Decimal | None  # None: tem forma de número, mas sem leitura única
    next: int
    multiplier: int | None
    # "um"/"one" sozinho: só vira valor se um vizinho disser ("um ou dois mil").
    bare_one: bool = False


class _Reader:
    """Lê números de uma lista de tokens. Um token bloqueado interrompe a leitura."""

    def __init__(self, folded: str, blocked: list[tuple[int, int]]) -> None:
        self.folded = folded
        self.tokens = [
            _Token(match.lastgroup, match.group(), *match.span())  # type: ignore[arg-type]
            for match in _TOKEN.finditer(folded)
            if not any(start < match.end() and match.start() < end for start, end in blocked)
        ]

    def _at(self, index: int) -> _Token:
        if index < len(self.tokens):
            return self.tokens[index]
        return _Token("symbol", "", len(self.folded), len(self.folded))

    def _word(self, index: int) -> str:
        token = self._at(index)
        return token.text if token.kind == "word" else ""

    def _touching(self, index: int) -> bool:
        """O token está colado ao anterior ("10k", "1M")."""
        return index > 0 and self._at(index - 1).end == self._at(index).start

    def _next_to(self, index: int) -> bool:
        """Nada além de espaço entre este token e o anterior (um trecho bloqueado separa)."""
        previous, current = self._at(index - 1), self._at(index)
        return not self.folded[previous.end : current.start].strip()

    def multiplier(self, index: int) -> int | None:
        word = self._word(index)
        after_digits = index > 0 and self._at(index - 1).kind == "number"
        if not self._next_to(index):
            return None
        if word == "m" and after_digits and self._touching(index):
            return 1_000_000
        if word in lexicon.DIGIT_ONLY_MULTIPLIERS and not after_digits:
            return None
        if word == "bi" and _BI_AS_PREFIX.match(self.folded, self._at(index).end):
            return None
        return lexicon.MULTIPLIERS.get(word)

    def _half_after(self, index: int) -> int | None:
        """Índice depois de "e meio" / "and a half", se for isso que vem."""
        if self._word(index) not in lexicon.AND_WORDS:
            return None
        index += 1
        if self._word(index) in lexicon.ARTICLES:
            index += 1
        return index + 1 if self._word(index) in lexicon.HALF_WORDS else None

    def _below_hundred(self, index: int) -> tuple[int, int] | None:
        word = self._word(index)
        if word in lexicon.TENS:
            value, index = lexicon.TENS[word], index + 1
            # "vinte e cinco", "twenty-five", "twenty five"
            joined = index + 1 if self._word(index) == "e" or self._at(index).text == "-" else index
            unit = lexicon.UNITS.get(self._word(joined), 0)
            return (value + unit, joined + 1) if unit else (value, index)
        for table in (lexicon.TEENS, lexicon.UNITS):
            if word in table:
                return table[word], index + 1
        return None

    def _plus_below_hundred(self, base: int, index: int) -> tuple[int, int]:
        """Completa uma centena: "cento e vinte", "two hundred and fifty"."""
        start = index + 1 if self._word(index) in lexicon.AND_WORDS else index
        rest = self._below_hundred(start)
        # "duzentos e dois mil" soma; "cem e 1 filho" não chega aqui (algarismo).
        if rest and rest[0] and self._next_to(start):
            return base + rest[0], rest[1]
        return base, index

    def _group(self, index: int) -> tuple[Decimal | None, int] | None:
        group = self._whole_group(index)
        if group is None or self._word(group[1]) not in lexicon.DECIMAL_WORDS:
            return group
        value, after = group
        decimals = self._spoken_decimals(after + 1)
        if value is None or decimals is None:
            return group
        return Decimal(f"{value}.{decimals[0]}"), decimals[1]

    def _spoken_decimals(self, index: int) -> tuple[str, int] | None:
        """ "vírgula vinte e cinco", "point two five": em inglês, algarismo por algarismo."""
        token = self._at(index)
        if token.kind == "number":
            return (token.text, index + 1) if token.text.isdigit() else None
        digits = ""
        while self._word(index) in lexicon.UNITS:
            digits += str(lexicon.UNITS[self._word(index)])
            index += 1
        if digits:
            return digits, index
        tens = self._below_hundred(index)
        return (str(tens[0]), tens[1]) if tens else None

    def _whole_group(self, index: int) -> tuple[Decimal | None, int] | None:
        """Um grupo menor que mil por extenso, ou qualquer número em algarismos."""
        token = self._at(index)
        if token.kind == "number":
            multiplier = self.multiplier(index + 1)
            if self._word(index + 1) in lexicon.HUNDRED:
                value = parse_numeral(token.text, 1_000_000)
                return (value * 100 if value is not None else None), index + 2
            return parse_numeral(token.text, multiplier), index + 1

        word = self._word(index)
        if word in lexicon.HUNDREDS:
            total, index = self._plus_below_hundred(lexicon.HUNDREDS[word], index + 1)
            return Decimal(total), index
        if word in lexicon.HUNDRED:
            total, index = self._plus_below_hundred(100, index + 1)
            return Decimal(total), index
        if word in lexicon.ARTICLES:
            if self._word(index + 1) in lexicon.HUNDRED:
                return self._group(index + 1)
            english = self._word(index + 1) in {"thousand", "million", "billion", "grand"}
            return (Decimal(1), index + 1) if english else None

        small = self._below_hundred(index)
        if small is None:
            return None
        total, index = small
        if self._word(index) in lexicon.HUNDRED:
            total, index = self._plus_below_hundred(total * 100, index + 1)
        return Decimal(total), index

    def _tail_belongs(self, index: int, value: Decimal, next_index: int, unit: int) -> bool:
        """"15 mil e 500" continua o número; "8 mil e 2 filhos" começou outra coisa."""
        if unit != 1_000 or value != value.to_integral_value() or value >= 1_000:
            return False
        after = self.folded[self._at(next_index - 1).end :]
        if _COUNTED.match(after) or _PERCENT.match(after):
            return False
        if self._at(index).kind == "number":
            return value >= 100 or _CURRENCY_AFTER.match(after) is not None
        return True

    def _tail_start(self, index: int) -> int:
        if self._word(index) in lexicon.AND_WORDS:
            return index + 1
        # "two thousand, five hundred": a vírgula só continua o número antes de "hundred".
        if self._at(index).text == "," and self._word(index + 2) in lexicon.HUNDRED:
            return index + 1
        return index

    def number(self, index: int) -> _Number | None:
        """O maior número válido que começa neste token."""
        word = self._word(index)
        if word in lexicon.HALF_WORDS:
            after = index + 2 if self._word(index + 1) in lexicon.ARTICLES else index + 1
            multiplier = self.multiplier(after)
            if multiplier:
                return _Number(Decimal(multiplier) / 2, after + 1, multiplier)
            return None

        total = Decimal(0)
        last: int | None = None
        while True:
            start = index if last is None else self._tail_start(index)
            if last is not None and not self._next_to(start) and self._at(start - 1).text != ",":
                break
            group = self._group(start)
            # "mil" sem nada antes é 1.000, inclusive em "dois milhões e mil".
            if group is None and self._word(start) == "mil":
                group = (Decimal(1), start)
            if group is None:
                break
            value, after = group

            half = self._half_after(after)
            if half and self.multiplier(half):
                value, after = (value + Decimal("0.5") if value is not None else None), half

            multiplier = self.multiplier(after)
            if multiplier:
                if last is not None and multiplier >= last:
                    break
                if value is None:
                    return _Number(None, after + 1, multiplier)
                total, last, index = total + value * multiplier, multiplier, after + 1
                half = self._half_after(index)
                if half and not self.multiplier(half):
                    return _Number(total + Decimal(multiplier) / 2, half, multiplier)
                continue

            if last is None:
                if value is not None and half:
                    return _Number(value + Decimal("0.5"), half, None)
                bare_one = word in lexicon.ONE_WORDS and after == index + 1
                return _Number(value, after, None, bare_one)
            if value is None or not self._tail_belongs(start, value, after, last):
                # "1 milhão e quinhentos" é 1.000.500 ou 1,5 milhão? Não dá para saber.
                spoken = last > 1_000 and value is not None and start != index
                if spoken and not _COUNTED.match(self.folded[self._at(after - 1).end :]):
                    return _Number(None, after, last)
                break
            return _Number(total + value, after, last)

        return _Number(total, index, last) if last is not None else None


# ------------------------------------------------------------------ em volta do número

# Moeda que o cliente citou e o banco não atende (bitcoin, peso chileno, rupia). "XXX" é o
# código da ISO 4217 para "nenhuma moeda". Sem ele, "5 mil bitcoins" seriam 5 mil reais.
UNSERVED_CURRENCY = "XXX"

_NAMES = {code: re.compile(rf"(?:{names})(?!\w)") for code, names in lexicon.CURRENCY_NAMES}
_SYMBOL_ALTERNATIVES = "|".join(pattern for _, pattern in lexicon.CURRENCY_SYMBOLS)
_CODES = "|".join(code.lower() for code in lexicon.CURRENCY_CODES)
_ANY_NAME = "|".join(names for _, names in lexicon.CURRENCY_NAMES)

# O hífen só é sinal colado ao valor ou no começo do texto: "5-8 mil" é uma faixa e em
# "limite - 5000" ele separa o rótulo.
_BEFORE = re.compile(
    r"(?P<minus>(?<![\w.,)])-(?!\s)|^\s*-\s)?"
    rf"(?:(?P<symbol>{_SYMBOL_ALTERNATIVES}|{lexicon.UNSUPPORTED_SYMBOLS}|(?<!\w)rs"
    rf"|(?<!\w)(?:{_CODES}|{lexicon.UNSUPPORTED_CODES})|\$)\s?(?P<minus2>-)?)?\s?$"
)
_NEGATIVE_WORD = re.compile(r"(?:^\s*|(?<!\w)(?:negative|negativo|negativa)\s+)(?:menos\s+|minus\s+)?$")

_CURRENCY_AFTER = re.compile(
    rf"\s?(?:de\s+)?(?:{_ANY_NAME}|real(?!\s\w)|{lexicon.UNSUPPORTED_CURRENCIES})(?!\w)"
    # "9000 US$": o símbolo também vem depois, e sem lê-lo seriam 9.000 na moeda da conta.
    rf"|\s?(?:{_SYMBOL_ALTERNATIVES}|{lexicon.UNSUPPORTED_SYMBOLS})"
)
_CURRENCY_IN = re.compile(rf"\s(?:em|in)\s+(?:{_ANY_NAME})(?!\w)")
_CONVERSION = lexicon.alternatives(
    r"quanto|quantos|quantas|quant[oa] (?:e|da|vale)|how much|how many|converter|converte|convert"
    r"|exchange|cambio|cotacao|rate|worth|what is|what's"
)
_CENTS = re.compile(r"\s?(?P<unit>centavos?|cents?)(?!\w)")
_PERCENT = re.compile(r"\s?(?:%|por ?cento|percent|per cent|pct)")
_COUNTED = re.compile(
    rf"\s?(?:(?:{lexicon.DEPENDENT_ADJECTIVES})\s+)?(?P<noun>{lexicon.COUNT_NOUNS})(?!\w)"
)
_PERIOD_NOUN: dict[str, Period] = {
    "mes": "month", "month": "month", "ano": "year", "year": "year",
    "semana": "week", "week": "week", "dia": "day", "day": "day",
}  # fmt: skip
_GLUED_LETTERS = re.compile(r"[a-z]")
# "12k5" e "1e5" são um valor só, escrito de um jeito que não dá para confirmar.
_DIGITS_THEN_LETTERS = re.compile(r"(?<!\w)\d[\d.,]*[a-z]+$")
# "10²", "2½ mil": o expoente e a fração mudam o número, e ler só o resto erraria calado.
_POWER_OR_FRACTION = re.compile(r"\d[⁰¹²³⁴-⁹½¼¾⅓⅔]|[½¼¾⅓⅔]\s?(?:mil|k\b|bi)")
# "1O mil" com a letra O, ".5 mil" sem o zero: pular o pedaço ilegível deixaria só o "mil".
_TYPO_BEFORE_SCALE = re.compile(r"[a-z]+\s?(?:mil|thousand|milh\w+|million)(?!\w)")
_BARE_DECIMAL = re.compile(r"(?:^|[\s$-])[.,]$")
_BI_AS_PREFIX = re.compile(r"\s?-?\s?(?:week|month|annual|semanal|mensal|anual)")

# Período, como se diz e o que vem depois da barra ("/mês").
_PERIOD_WORDS: tuple[tuple[Period, str, str], ...] = (
    ("year", r"(?:por|ao|no|todo|cada) ano|anua(?:l|is|lmente)|(?:a|per|each|every) (?:year|yr)"
             r"|per annum|yearly|annual(?:ly)?", r"ano|year|yr"),
    ("week", r"(?:por|toda|cada|na) semana|semana(?:l|is|lmente)|(?:a|per|each|every) week"
             r"|weekly", r"semana|week|wk"),
    # "todo dia 5 recebo 3 mil" diz quando, não quanto por dia.
    ("day", r"(?:por|ao|todo|cada) dia(?!\s+\d)|diari[oa]s?|(?:a|per|each|every) day|daily",
            r"dia|day"),
    ("month", r"(?:por|ao|no|todo|cada) mes|mensa(?:l|is|lmente)|(?:a|per|each|every) month"
              r"|monthly", r"mes|month|mo"),
)  # fmt: skip
_PERIODS: list[tuple[Period, re.Pattern[str]]] = [
    (period, re.compile(rf"(?<!\w)(?:{pattern})(?!\w)|/\s?(?:{slash})(?!\w)"))
    for period, pattern, slash in _PERIOD_WORDS
]
# Os que só um país conhece, na ordem em que são testados.
_PAY_PERIODS: dict[str, list[tuple[Period, re.Pattern[str]]]] = {
    code: [
        # A barra vem colada ao número: "$25/hour".
        (cast(Period, period), re.compile(rf"(?:(?<!\w)|(?=/))(?:{pattern})(?!\w)"))
        for period, pattern in words.pay_periods
    ]
    for code, words in lexicon.DIALECTS.items()
}
# Fora da tabela porque o ponto de "p.a." também termina oração.
_PER_ANNUM = re.compile(r"\s?[pa]\.\s?a(?:\.|(?!\w))")
# Hora, quinzena e trimestre não cabem em `Period`, e tratar como mês erraria por muito.
_UNSUPPORTED_PERIOD = re.compile(
    r"\s?(?:(?:reais|dollars?)\s)?(?:(?:(?:por|a|an|ao|per|cada|each)\s|/\s?)"
    r"(?:hora|hour|hr|h|quinzena|fortnight|bimestre|trimestre|semestre|quarter)(?!\w)"
    r"|quinzena\w*|bi-?\s?weekly|bi-?monthly|quarterly|(?:bi|tri|se)mestra(?:l|is)(?!\w)"
    r"|every (?:\w+ )?(?:weeks|months|days)|every other (?:week|month)"
    r"|a cada \w+ (?:dias|semanas|meses)|de \w+ em \w+ dias)"
)

_MORE_BEFORE = re.compile(
    r"(?<!\w)(?:(?:em\s+)?mais|another|(?:an?\s+)?(?:extra|additional)|plus|add|adicion\w+"
    r"|acrescent\w+|som(?:a|ar|e)|aumentar?|aumente|subir|suba|sobe|increase|raise)\s+"
    r"(?:uns\s+|umas\s+|about\s+)?$|(?<![\w\d])\+\s?$"
)
_LESS_BEFORE = re.compile(
    r"(?<!\w)(?:menos|minus|tir(?:a|ar|e)|diminu(?:ir|i|a)|reduz(?:ir|a)?|baix(?:ar|a|e)"
    r"|abaix(?:ar|a|e)|cort(?:ar|a|e)|reduce|lower|decrease)\s+(?:uns\s+|umas\s+|about\s+)?$"
)
_NOT_A_DELTA = re.compile(r"(?<!\w)(?:(?:mais|more) (?:ou|or) (?:menos|less)|pelo menos|ao menos)\s+$")
_MORE_AFTER = re.compile(r"\s(?:a mais|more(?! than| or)|extra|on top|higher|additional)(?!\w)")
_LESS_AFTER = re.compile(r"\s(?:a menos|less(?! than)|lower)(?!\w)")
_BY = re.compile(r"(?<!\w)(?:by|em|in)\s+(?:uns\s+|about\s+)?$")
_RAISE = lexicon.alternatives(lexicon.RAISE_VERBS)
_LOWER = lexicon.alternatives(lexicon.LOWER_VERBS)
_CHANGE = lexicon.alternatives(
    f"{lexicon.RAISE_VERBS}|{lexicon.LOWER_VERBS}|{lexicon.CHANGE_VERBS}"
)

_CLAUSE_END = re.compile(r"[;!?\n]|,(?!\d)|\.(?!\d)|\s(?:mas|but|porem)\s")

_MINIMUM_WAGES = re.compile(
    r"\s+(?:(?P<full>salarios?\s+minimos?|minimum\s+(?:wages?|salar(?:y|ies)))"
    r"|salarios?(?!\s+(?:de|mensa\w+)))(?P<half>\s+e\s+meio)?(?!\w)"
)
_ONE_MINIMUM_WAGE = re.compile(
    r"(?<!\w)(?:ganho|recebo|tiro|earn|make|get|paid|on)\s+(?:o |the )?"
    r"(?P<wage>salario minimo|minimum wage)(?!\w)"
)
# "dobrar meu limite", "cortar pela metade". Entre o verbo e o limite só cabem
# determinantes: "double check my limit" não pede o dobro de nada.
_THE_LIMIT = (
    r"(?=\s+(?:(?:o|a|meu|esse|este|my|the|this|that|your|current|credit|card)\s+){0,3}"
    r"(?:limites?|limits?|credito?)(?!\w))"
)
_TIMES: list[tuple[int, re.Pattern[str]]] = [
    (percent, re.compile(rf"(?<!\w)(?:{pattern})(?!\w)"))
    for percent, pattern in (
        (100, rf"(?:dobr(?:ar|a|e)|duplic(?:ar|a)|double|twice|o dobro d[oe]){_THE_LIMIT}"),
        (200, rf"(?:triplic(?:ar|a)|triple){_THE_LIMIT}"),
        (-50, r"(?:limites?|limits?|it)\s+(?:pela|na|in|by|a)\s+(?:metade|half)"),
    )
]  # fmt: skip


class _Raw(NamedTuple):
    value: Decimal
    multiplier: int | None
    digits: bool
    bare_one: bool
    start: int
    end: int


# Quem faz um pedido cita dois ou três números. Uma mensagem com dezenas deles não tem um
# valor para achar, e procurar custa quadrático: 2.000 caracteres de "1 1 1" ocupavam o
# processo por quatro segundos.
_MAX_NUMBERS = 30

# "10 ou 12 mil", "entre 5 e 8 mil", "de 8 para 12 mil": o "mil" vale para os dois.
_SHARED = re.compile(r"\s?(?:ou|or|a|to|para|pra|e|and|-|ate)\s?")


def _read_numbers(reader: _Reader) -> tuple[list[_Raw], bool]:
    raw: list[_Raw] = []
    unclear = _POWER_OR_FRACTION.search(reader.folded) is not None
    index = 0
    while index < len(reader.tokens):
        token = reader.tokens[index]
        number = reader.number(index)
        if number is None:
            index += 1
            continue
        end = reader.tokens[number.next - 1].end
        following = reader.folded[end:]
        index = number.next
        before = reader.folded[max(0, token.start - 20) : token.start]
        if token.kind == "number" and (
            _DIGITS_THEN_LETTERS.search(before) or _BARE_DECIMAL.search(before)
        ):
            unclear = True
            continue
        glued_before = token.kind == "number" and re.search(
            rf"(?<!\w)(?!(?:rs|{_CODES})$)[a-z]+$", before
        )
        glued_after = _GLUED_LETTERS.match(following) and not _CURRENCY_AFTER.match(following)
        if glued_before or (glued_after and not _COUNTED.match(following)):
            unclear = unclear or _TYPO_BEFORE_SCALE.match(following) is not None
            continue  # "covid19", "5g", "b2b"
        if number.value is None:
            unclear = True
            continue
        # "nineteen ninety": dois números colados sem escala são um ano falado.
        follow_up = reader.number(index) if token.kind == "word" and not number.multiplier else None
        if follow_up and reader._next_to(index) and reader.tokens[index].kind == "word":
            unclear = True
            index = follow_up.next
            continue
        raw.append(
            _Raw(
                number.value,
                number.multiplier,
                token.kind == "number",
                number.bare_one,
                token.start,
                end,
            )
        )
    return raw, unclear


def _share_multiplier(raw: list[_Raw], folded: str) -> list[_Raw]:
    shared = list(raw)
    for i in range(len(shared) - 2, -1, -1):
        first, second = shared[i], shared[i + 1]
        if (
            second.multiplier
            and not first.multiplier
            and first.value < second.value / second.multiplier
            and _SHARED.fullmatch(folded[first.end : second.start])
        ):
            shared[i] = first._replace(
                value=first.value * second.multiplier,
                multiplier=second.multiplier,
                bare_one=False,
            )
    return shared


def _clause_around(folded: str, start: int, end: int) -> tuple[int, int]:
    begin = 0
    for match in _CLAUSE_END.finditer(folded, 0, start):
        begin = match.end()
    stop = _CLAUSE_END.search(folded, end)
    return begin, stop.start() if stop else len(folded)


def _find_period(text: str) -> tuple[Period, int] | None:
    hits = [
        (match.start(), match.end(), period)
        for period, pattern in _PERIODS
        if (match := pattern.search(text))
    ]
    if not hits:
        return None
    _, end, period = min(hits)
    return period, end


def _currency_code(name: str) -> str:
    name = re.sub(r"^\s?(?:(?:de|em|in)\s+)?", "", name)
    if name == "real":
        return "BRL"
    if name in lexicon.BARE_PESO and (peso := lexicon.dialect().bare_peso):
        return peso
    if not name[-1].isalpha():
        return _symbol_code(name) or UNSERVED_CURRENCY
    return next(
        (code for code, pattern in _NAMES.items() if pattern.fullmatch(name)), UNSERVED_CURRENCY
    )


def _symbol_code(symbol: str | None) -> str | None:
    if not symbol:
        return None
    if symbol == "$":
        return lexicon.dialect().bare_dollar
    if symbol == "rs":
        return "BRL"
    for code, pattern in lexicon.CURRENCY_SYMBOLS:
        if re.fullmatch(pattern, symbol):
            return code
    return symbol.upper() if symbol.upper() in lexicon.CURRENCY_CODES else UNSERVED_CURRENCY


def _direction(before: str, after: str, clause: str) -> int:
    """+1 se o valor é um acréscimo, -1 se é uma redução, 0 se é o valor em si."""
    if _NOT_A_DELTA.search(before):
        return 0
    if _MORE_BEFORE.search(before) or _MORE_AFTER.match(after):
        return 1
    if _LESS_BEFORE.search(before) or _LESS_AFTER.match(after):
        return -1
    if _BY.search(before):
        if _LOWER.search(clause):
            return -1
        if _RAISE.search(clause):
            return 1
    return 0


# "1500ish", "15k-ish": quem arredonda disse o valor.
_ISH = re.compile(r"(?<=[\dk])-?ish(?![a-z])")


def scan(text: str) -> Scan:
    """Todos os valores do texto, com a posição de cada um em `compose(text)`."""
    original = compose(text)
    # Espaços no lugar das letras: as posições continuam valendo.
    folded = _ISH.sub(lambda ish: " " * len(ish.group()), fold(text))
    reader = _Reader(folded, _blocked_spans(text, folded))
    numbers, unclear = _read_numbers(reader)
    if len(numbers) > _MAX_NUMBERS:
        return Scan((), unclear=True)
    numbers = _share_multiplier(numbers, folded)

    found: list[LocatedAmount] = []
    period_used = consumed = 0
    for position, raw in enumerate(numbers):
        # "por CENTO" e "e CINQUENTA centavos" já entraram no valor anterior.
        if raw.start < consumed:
            continue
        begin, stop = _clause_around(folded, raw.start, raw.end)
        limit = min(stop, numbers[position + 1].start if position + 1 < len(numbers) else stop)
        following = folded[raw.end : limit]
        prefix = _BEFORE.search(folded[:raw.start])
        start = raw.start
        end = raw.end
        currency: str | None = None
        negative = False

        if prefix and prefix.group():
            currency = _symbol_code(prefix["symbol"])
            negative = bool(prefix["minus"] or prefix["minus2"])
            start = prefix.start() + len(prefix.group()) - len(prefix.group().lstrip())

        wages = _MINIMUM_WAGES.match(following)
        one_wage = lexicon.dialect().one_minimum_wage
        if wages and wages["full"] and not one_wage:
            unclear = True
            continue
        if wages and one_wage and (wages["full"] or wages["half"] or not raw.bare_one):
            count = raw.value + (Decimal("0.5") if wages["half"] else 0)
            located = Amount(
                count * get_settings().minimum_wage,
                "BRL",
                "month",
                "absolute",
                original[raw.start : raw.end + wages.end()],
            )
            found.append(LocatedAmount(located, raw.start, raw.end + wages.end()))
            continue
        if raw.bare_one and not _names_currency(currency, following):
            continue

        counted = _COUNTED.match(following)
        glued_period: Period | None = None
        if counted:
            glued_period = _PERIOD_NOUN.get(counted["noun"]) if raw.multiplier or currency else None
            if glued_period is None:
                continue
        paid = _pay_period(folded, raw, stop, limit, alone=not found)
        # Até o fim da oração, não até o próximo número: "every two weeks" tem um "two".
        if paid is None and _UNSUPPORTED_PERIOD.match(folded[raw.end : stop]):
            unclear = True
            continue

        value = raw.value
        clause = folded[begin:stop]
        kind: Kind = "absolute"

        if percent := _PERCENT.match(folded, raw.end):
            kind = "percent"
            end = consumed = percent.end()
        elif cent := _CENTS.match(following):
            value /= 100
            currency = "BRL" if cent["unit"].startswith("centavo") else None
            end += cent.end()
        elif named := _CURRENCY_AFTER.match(following):
            currency = _currency_code(named.group())
            end += named.end()
            if position + 1 < len(numbers):
                cents = numbers[position + 1]
                unit = _CENTS.match(folded, cents.end)
                if unit and re.fullmatch(r"\s+(?:e|and)\s+", folded[end : cents.start]):
                    value += cents.value / 100
                    end = consumed = unit.end()
        elif (
            currency is None
            and (inside := _CURRENCY_IN.match(following))
            and not _CONVERSION.search(folded)
        ):
            currency = _currency_code(inside.group())
            end += inside.end()

        before, after = folded[begin:start], folded[end:limit]
        direction = _direction(before, after, clause)
        if direction and kind == "absolute":
            kind = "delta"
        if direction:
            value *= direction
        elif negative or (_NEGATIVE_WORD.search(before) and re.search(r"menos|negativ", before)):
            value = -value

        period = paid or glued_period or ("year" if _PER_ANNUM.match(folded, end) else None)
        if period is None and (hit := _find_period(after)):
            period = hit[0]
            period_used = end + hit[1]
        elif period is None and (hit := _find_period(folded[max(begin, period_used) : start])):
            period = hit[0]

        amount = Amount(value, currency, period, kind, original[start:end].strip())
        found.append(LocatedAmount(amount, start, end))

    found.extend(_implicit_amounts(original, folded))
    found.sort(key=lambda item: item.start)
    return Scan(tuple(found), unclear or _names_no_single_value(folded))


def _pay_period(
    folded: str, raw: _Raw, stop: int, limit: int, *, alone: bool
) -> Period | None:
    """O período de um pagamento que não é por mês, onde o país sabe somá-lo ("every two weeks").

    Vale o mais perto depois do valor, antes do valor seguinte. Dito antes, e em outra oração ("I'm
    paid biweekly, about 1900"), só é dele se ele é o primeiro da mensagem.
    """
    periods = _PAY_PERIODS[get_country().code]
    after = [
        (match.start(), period)
        for period, pattern in periods
        if (match := pattern.search(folded, raw.end, stop)) and match.start() <= limit
    ]
    if after:
        return min(after)[1]
    if not alone or _find_period(folded[raw.end : limit]):
        return None
    return next((period for period, pattern in periods if pattern.search(folded, 0, raw.start)), None)


def _names_currency(currency: str | None, following: str) -> bool:
    """"um real", "one dollar", "1 euro": com moeda ao lado, "um" é um valor."""
    return currency is not None or _CURRENCY_AFTER.match(following) is not None


def _names_no_single_value(folded: str) -> bool:
    """ "Six figures", e o salário mínimo onde ele não é um só: há dinheiro na frase, e não o valor."""
    if _NO_SINGLE_VALUE[get_country().code].search(folded):
        return True
    return not lexicon.dialect().one_minimum_wage and _ONE_MINIMUM_WAGE.search(folded) is not None


def _implicit_amounts(original: str, folded: str) -> list[LocatedAmount]:
    """Valores ditos sem número: "ganho salário mínimo", "dobrar meu limite"."""
    wages = _ONE_MINIMUM_WAGE.finditer(folded) if lexicon.dialect().one_minimum_wage else ()
    implicit = [
        LocatedAmount(
            Amount(
                get_settings().minimum_wage,
                "BRL",
                "month",
                "absolute",
                original[slice(*match.span("wage"))],
            ),
            *match.span("wage"),
        )
        for match in wages
    ]
    for percent, pattern in _TIMES:
        implicit.extend(
            LocatedAmount(
                Amount(Decimal(percent), None, None, "percent", original[slice(*match.span())]),
                *match.span(),
            )
            for match in pattern.finditer(folded)
        )
    return implicit


# ------------------------------------------------------------------ um valor só

_FROM = re.compile(r"(?<!\w)(?:de|from|dos|do)\s+$")
_ARROW = re.compile(r"\s*(?:para|pra|to|ate|->|=>|→|>)\s*(?:os\s+|uns\s+)?")
_TARGET = re.compile(r"(?<!\w)(?:para|pra|to|at)\s+(?:uns\s+|os\s+|about\s+)?$")
_WISHED = re.compile(
    rf"(?<!\w)(?:{lexicon.WISH_VERBS})\s+(?:\w+\s+){{0,3}}?(?:de\s+|of\s+)?$"
)
_ALTERNATIVE = re.compile(r"(?<!\w)(?:ou|or)(?!\w)")
# "12 mil não, 10 mil": em português a recusa também vem depois.
_REFUSED_AFTER = re.compile(r"\s+(?:nao|not)\s*(?:[,.;!]|$)")
_REFUSED = re.compile(
    r"(?<!\w)(?:nao|not|\w+n't|instead of|em vez de|ao inves de|rather than|nem)\s+"
    r"(?:(?:quero|queria|want|e|era|eram|foi|sao|por|para|a|os|as|preciso|need)\s+){0,2}$"
)
CORRECTION = re.compile(
    r"(?<!\w)(?:na verdade|quer dizer|ou melhor|melhor dizendo|digo|corrigindo|corrige"
    r"|desculpa|desculpe|errei|me enganei|actually|i mean|i meant|sorry|make that|wait"
    r"|correction|scratch that|my mistake)(?!\w)|,\s*(?:nao|no)\s*,"
)


def is_refused(folded: str, item: LocatedAmount) -> bool:
    """O valor foi citado para dizer que não é ele ("não 10 mil", "a renda não é 5 mil")."""
    return bool(
        _REFUSED.search(folded[: item.start]) or _REFUSED_AFTER.match(folded, item.end)
    )


def extract_amount(text: str) -> Amount | None:
    """O valor de que a mensagem fala, ou `None` se não houver um só.

    Resolve o que a frase resolve ("de 8 mil para 12 mil", "não 10 mil, 12 mil",
    "5 mil, na verdade 7 mil") e desiste no resto ("10 ou 12 mil"): perguntar de novo
    custa um turno, aprovar o valor errado custa a confiança.
    """
    result = scan(text)
    if result.unclear or not result.found:
        return None

    folded = fold(text)
    found = list(result.found)

    # Um valor que só foi recusado não é "o valor da mensagem": quem recebesse 12.000 de
    # "12 mil não" teria que lembrar de perguntar se era uma recusa.
    found = [item for item in found if not is_refused(folded, item)]
    if not found:
        return None

    for i in range(len(found) - 1, 0, -1):
        if CORRECTION.search(folded[found[i - 1].end : found[i].start]):
            found = found[i:]
            break

    distinct = {replace(item.amount, text=""): item for item in reversed(found)}
    if len(distinct) == 1:
        return found[0].amount

    if len(found) == 2:
        first, second = found
        between = folded[first.end : second.start]
        moves = _FROM.search(folded[: first.start]) or _CHANGE.search(folded[: first.start])
        if moves and _ARROW.fullmatch(between):
            return second.amount

    if _ALTERNATIVE.search(folded[found[0].end : found[-1].start]):
        return None
    wished = [item for item in found if _WISHED.search(folded[: item.start])]
    # "5k to 8k" sozinho é uma faixa; com um verbo ("raise it to 8k") é um destino.
    targets = [
        item
        for item in found
        if _TARGET.search(folded[: item.start]) and _CHANGE.search(folded[: item.start])
    ]
    for marked in (targets, wished):
        if len(marked) == 1:
            return marked[0].amount
    return None


def find_amounts(text: str) -> list[Amount]:
    """Todos os valores da mensagem, na ordem em que aparecem."""
    return [item.amount for item in scan(text).found]
