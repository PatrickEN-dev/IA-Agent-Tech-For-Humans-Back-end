"""Escreve um inteiro por extenso nos dois idiomas, para o teste de ida e volta.

Fica nos testes de propósito: é um segundo caminho, independente do parser. Se o léxico do
parser errar uma palavra, o erro não se repete aqui.
"""

_PT_UNITS = (
    "zero um dois três quatro cinco seis sete oito nove dez onze doze treze quatorze quinze "
    "dezesseis dezessete dezoito dezenove"
).split()
_PT_TENS = "_ _ vinte trinta quarenta cinquenta sessenta setenta oitenta noventa".split()
_PT_HUNDREDS = (
    "_ cento duzentos trezentos quatrocentos quinhentos seiscentos setecentos oitocentos novecentos"
).split()
_EN_UNITS = (
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen "
    "sixteen seventeen eighteen nineteen"
).split()
_EN_TENS = "_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()


def _pt_below_thousand(n: int) -> str:
    if n == 100:
        return "cem"
    parts = []
    if n >= 100:
        parts.append(_PT_HUNDREDS[n // 100])
        n %= 100
    if n >= 20:
        parts.append(_PT_TENS[n // 10])
        n %= 10
    if n:
        parts.append(_PT_UNITS[n])
    return " e ".join(parts)


def portuguese(n: int) -> str:
    if n == 0:
        return "zero"
    millions, rest = divmod(n, 1_000_000)
    thousands, units = divmod(rest, 1_000)
    parts = []
    if millions:
        parts.append("um milhão" if millions == 1 else f"{_pt_below_thousand(millions)} milhões")
    if thousands:
        parts.append("mil" if thousands == 1 else f"{_pt_below_thousand(thousands)} mil")
    if units:
        parts.append(_pt_below_thousand(units))
    # "mil e quinhentos", mas "mil duzentos e trinta"
    last_is_round = units and (units <= 100 or units % 100 == 0)
    if len(parts) > 1 and last_is_round:
        return f"{' '.join(parts[:-1])} e {parts[-1]}"
    return " ".join(parts)


def _en_below_thousand(n: int) -> str:
    parts = []
    if n >= 100:
        parts.append(f"{_EN_UNITS[n // 100]} hundred")
        n %= 100
    if n >= 20:
        tens = _EN_TENS[n // 10]
        parts.append(f"{tens}-{_EN_UNITS[n % 10]}" if n % 10 else tens)
    elif n:
        parts.append(_EN_UNITS[n])
    return " and ".join(parts)


def english(n: int) -> str:
    if n == 0:
        return "zero"
    millions, rest = divmod(n, 1_000_000)
    thousands, units = divmod(rest, 1_000)
    parts = []
    if millions:
        parts.append(f"{_en_below_thousand(millions)} million")
    if thousands:
        parts.append(f"{_en_below_thousand(thousands)} thousand")
    if units:
        joiner = "and " if parts and units < 100 else ""
        parts.append(joiner + _en_below_thousand(units))
    return " ".join(parts)
