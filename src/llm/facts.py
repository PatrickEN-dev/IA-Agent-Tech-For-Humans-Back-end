"""Lê todos os números de um texto, em português e em inglês, para o guarda comparar.

Não é o parser de valores do cliente (`src/nlu/amounts.py`), e a diferença é o lado do
erro: lá, dúvida vira abstenção e uma pergunta; aqui, dúvida vira rejeição. O guarda
compara o que o código escreveu com o que o modelo escreveu, então um número que ele não
soube ler precisa contar como diferente, nunca como ausente.

Compara-se valor, não texto: "R$ 15.000,00", "R$ 15,000.00", "15 mil reais" e "quinze mil
reais" são o mesmo fato, e "R$ 15,000,000.00" não é.
"""

import re
import unicodedata
from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class FoldedText:
    """Texto sem acento e em minúsculas que ainda sabe apontar para o original.

    O trecho devolvido ao visitante precisa ser o que ele digitou, para a tela conseguir
    destacá-lo.
    """

    original: str
    text: str
    offsets: tuple[int, ...]

    def excerpt(self, start: int, end: int) -> str:
        return self.original[self.offsets[start] : self.offsets[end - 1] + 1]


def fold(text: str) -> FoldedText:
    chars: list[str] = []
    offsets: list[int] = []
    for index, original in enumerate(text):
        for char in unicodedata.normalize("NFKD", original).lower():
            # "M*" são acentos soltos; "Cf" são invisíveis usados para partir palavras.
            if unicodedata.category(char)[0] == "M" or unicodedata.category(char) == "Cf":
                continue
            chars.append("'" if char == "’" else char)
            offsets.append(index)
    return FoldedText(text, "".join(chars), tuple(offsets))


@dataclass(frozen=True)
class Token:
    kind: str  # num | word | symbol | newline | other
    text: str
    start: int
    end: int


_TOKEN = re.compile(
    r"(?P<symbol>(?:r|us|u|a|c)?\$|[€£¥%])"
    r"|(?P<num>\d+(?:[.,]\d+)*)"
    r"|(?P<word>[^\W\d_]+(?:'[^\W\d_]+)*)"
    r"|(?P<newline>\n)"
    r"|(?P<other>\S)"
)


def tokenize(folded: str) -> list[Token]:
    return [
        Token(m.lastgroup or "other", m.group(), m.start(), m.end())
        for m in _TOKEN.finditer(folded)
    ]


@dataclass(frozen=True)
class Fact:
    """Um número do texto. `key` é o valor, ou o próprio texto quando a forma é inválida."""

    key: Decimal | str
    unit: str | None
    start: int
    end: int
    first_token: int
    last_token: int


CURRENCY_WORDS: dict[str, str] = {
    word: code
    for code, words in {
        "BRL": "r$ brl real reais",
        "USD": "$ us$ u$ usd dolar dolares dollar dollars buck bucks",
        "EUR": "€ eur euro euros",
        "GBP": "£ gbp libra libras pound pounds sterling quid",
        "JPY": "¥ jpy iene ienes yen",
        "ARS": "ars peso pesos",
        "CAD": "c$ cad",
        "AUD": "a$ aud",
        "CHF": "chf franco francos franc francs",
        "CNY": "cny yuan",
    }.items()
    for word in words.split()
}
_PERCENT_WORDS = frozenset({"%", "percent", "percentage", "pct"})

_SMALL: dict[str, int] = {
    word: value
    for value, words in {
        0: "zero",
        1: "um uma one",
        2: "dois duas two",
        3: "tres three",
        4: "quatro four",
        5: "cinco five",
        6: "seis six",
        7: "sete seven",
        8: "oito eight",
        9: "nove nine",
        10: "dez ten",
        11: "onze eleven",
        12: "doze twelve",
        13: "treze thirteen",
        14: "quatorze catorze fourteen",
        15: "quinze fifteen",
        16: "dezesseis sixteen",
        17: "dezessete seventeen",
        18: "dezoito eighteen",
        19: "dezenove nineteen",
        20: "vinte twenty",
        30: "trinta thirty",
        40: "quarenta forty",
        50: "cinquenta fifty",
        60: "sessenta sixty",
        70: "setenta seventy",
        80: "oitenta eighty",
        90: "noventa ninety",
        100: "cem cento",
        200: "duzentos duzentas",
        300: "trezentos trezentas",
        400: "quatrocentos quatrocentas",
        500: "quinhentos quinhentas",
        600: "seiscentos seiscentas",
        700: "setecentos setecentas",
        800: "oitocentos oitocentas",
        900: "novecentos novecentas",
    }.items()
    for word in words.split()
}
_SCALES: dict[str, int] = {
    word: value
    for value, words in {
        1_000: "mil k thousand thousands grand",
        1_000_000: "milhao milhoes mi mm m million millions",
        1_000_000_000: "bilhao bilhoes bi bn b billion billions",
        1_000_000_000_000: "trilhao trilhoes tri trillion trillions",
    }.items()
    for word in words.split()
}
_HUNDRED = frozenset({"hundred", "hundreds"})
_CONNECTORS = frozenset({"e", "and", "-"})
_MINUS = frozenset({"-", "–", "—"})
# "um momento" e "one moment" não são o número 1; "um dólar" e "um milhão" são.
_ARTICLES = frozenset({"um", "uma", "one", "a", "an"})

NUMBER_WORDS = frozenset(_SMALL) | {w for w in _SCALES if len(w) > 2} | _HUNDRED


def parse_shape(text: str) -> Decimal | None:
    """Decide pelo desenho do número qual separador é decimal, sem perguntar o idioma."""
    separators = [c for c in text if c in ".,"]
    if not separators:
        return Decimal(text)
    last = separators[-1]
    integer, _, tail = text.rpartition(last)
    if len(set(separators)) == 2:
        thousands = "." if last == "," else ","
        groups = integer.split(thousands)
        return _join(groups, tail) if last not in integer else None
    if len(separators) > 1:
        return _join(text.split(last), "")
    if len(tail) == 3 and len(integer) <= 3 and integer != "0":
        return _join([integer, tail], "")
    return Decimal(f"{integer}.{tail}")


def _join(groups: list[str], decimals: str) -> Decimal | None:
    head, *rest = groups
    if len(head) > 3 or any(len(group) != 3 for group in rest):
        return None
    return Decimal("".join(groups) + (f".{decimals}" if decimals else ""))


def _read_quantity(tokens: list[Token], start: int) -> tuple[Decimal | str, int] | None:
    """Lê a quantidade que começa em `start` e devolve (valor, primeiro token depois dela)."""
    total = Decimal(0)
    current: Decimal | None = None
    smallest_scale: int | None = None
    last_kind = ""
    end = start
    index = start

    while index < len(tokens):
        token = tokens[index]
        word = token.text
        if token.kind == "num":
            # Dois números seguidos são dois fatos, a menos que o primeiro tenha escala:
            # "2 mil e 500".
            if last_kind not in ("", "scale"):
                break
            value = parse_shape(word)
            if value is None:
                return (word, index + 1) if last_kind == "" else (word, end)
            if smallest_scale is not None and value >= smallest_scale:
                break
            current = value
            last_kind = "num"
        elif token.kind == "word" and word in _SMALL:
            if last_kind == "num" or (smallest_scale and _SMALL[word] >= smallest_scale):
                break
            current = (current or Decimal(0)) + _SMALL[word]
            last_kind = "small"
        elif token.kind == "word" and word in _HUNDRED:
            current = (current or Decimal(1)) * 100
            last_kind = "small"
        elif token.kind == "word" and word in _SCALES:
            # "m", "b" e "k" sozinhos são letras; só viram escala coladas a uma quantidade.
            if current is None and (len(word) < 3 or last_kind == "scale"):
                break
            scale = _SCALES[word]
            if smallest_scale is not None and scale >= smallest_scale:
                break
            total += (Decimal(1) if current is None else current) * scale
            current, smallest_scale, last_kind = None, scale, "scale"
        elif word in ("a", "an") and index == start:
            following = tokens[index + 1].text if index + 1 < len(tokens) else ""
            if following not in _HUNDRED and not (following in _SCALES and len(following) > 2):
                return None
        elif word in _CONNECTORS and last_kind in ("small", "scale"):
            after = tokens[index + 1] if index + 1 < len(tokens) else None
            if after is None or not (after.kind == "num" or after.text in NUMBER_WORDS):
                break
            if after.kind == "num" and last_kind != "scale":
                break
            index += 1
            continue
        else:
            break
        index += 1
        end = index

    if not last_kind:
        return None
    return total + (current or Decimal(0)), end


def _unit_of(token: Token | None) -> str | None:
    if token is None:
        return None
    if token.text in _PERCENT_WORDS:
        return "%"
    return CURRENCY_WORDS.get(token.text)


def extract_facts(tokens: list[Token]) -> list[Fact]:
    """Todos os números do texto, com a moeda ou o percentual que os acompanha."""

    def at(position: int) -> Token | None:
        return tokens[position] if 0 <= position < len(tokens) else None

    facts: list[Fact] = []
    index = 0
    while index < len(tokens):
        quantity = _read_quantity(tokens, index)
        if quantity is None:
            index += 1
            continue
        key, after = quantity

        first = index
        previous = at(first - 1)
        negative = False
        # "R$ -500" e "-500": o sinal só vale colado ao número, ou "2026-2027" viraria um.
        if previous and previous.text in _MINUS and previous.end == tokens[first].start:
            before = at(first - 2)
            if before is None or before.end < previous.start or before.kind == "symbol":
                negative = True
                first -= 1
                previous = at(first - 1)
        prefix = _unit_of(previous)
        if prefix:
            first -= 1
            # "-R$ 500,00" é tão negativo quanto "R$ -500,00".
            sign = at(first - 1)
            if sign and sign.text in _MINUS and sign.end == tokens[first].start:
                negative = True
                first -= 1

        last = after - 1
        following = at(after)
        if following and following.text in ("de", "of", "por") and at(after + 1):
            if tokens[after + 1].text in CURRENCY_WORDS or (
                following.text == "por" and tokens[after + 1].text == "cento"
            ):
                after += 1
                following = at(after)
        suffix = "%" if following and following.text == "cento" else _unit_of(following)
        # "1 USD = 5,38 BRL": sem prefixo, a moeda que vem depois é a do número. Com os dois
        # ("R$ 5 dólares") não há leitura segura, então a unidade não casa com nenhuma.
        if suffix and prefix and suffix != prefix:
            unit: str | None = f"{prefix}/{suffix}"
        else:
            unit = prefix or suffix
        if suffix:
            last = after

        single_article = last == index and tokens[index].text in _ARTICLES
        if not (single_article and unit is None):
            if negative and isinstance(key, Decimal):
                key = -key
            facts.append(
                Fact(key, unit, tokens[first].start, tokens[last].end, first, last)
            )
        index = max(last + 1, index + 1)
    return facts
