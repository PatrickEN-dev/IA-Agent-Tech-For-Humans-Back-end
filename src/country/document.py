"""O documento do cliente em cada país, e o número que o banco nunca pede: o Social Security.

O brasileiro entra com o CPF. O americano entra com um Customer ID, que só existe neste banco: `AG`,
sete dígitos e um verificador. São oito dígitos de propósito, porque um Social Security tem nove, e um
nunca pode ser o outro. Os dois documentos são a chave da conta e cabem na mesma coluna.

Quem abre a página em inglês vê "tax ID" e pode digitar o número de verdade. O banco não tem o que
fazer com ele, então ele não entra: aqui está a regra que o reconhece, a mesma da interface.

Os exemplos deste projeto só usam números que não são de ninguém: os que começam com 000 ou 666 e,
para o ITIN, os do grupo 12.
"""

import re
import secrets
import unicodedata
from dataclasses import dataclass
from typing import NamedTuple

from src.country.table import CountryCode, country_of
from src.utils.cpf import (
    CPF_LENGTH,
    format_cpf,
    is_valid_cpf,
    mask_cpf,
    random_valid_cpf,
    strip_cpf,
)

# O exemplo das perguntas. Não é de ninguém: nem o seed nem o sorteio o entregam.
EXAMPLE_CUSTOMER_ID = "AG48271936"
_CUSTOMER_ID_DIGITS = 8

_CUSTOMER_ID = re.compile(r"\s*ag-?(\d{4})-?(\d{4})\s*", re.IGNORECASE | re.ASCII)
# Dentro de uma frase. Doze dígitos não são um CPF com um sobrando, nem nove um Customer ID.
_WRITTEN_CPF = re.compile(
    r"(?<![\d])\d{3}[.\s-]{0,3}\d{3}[.\s-]{0,3}\d{3}[.\s-]{0,3}\d{2}(?![\d])"
)
_WRITTEN_CUSTOMER_ID = re.compile(
    # Os mesmos separadores do Social Security: com "AG.9203.5864" fora daqui, a resposta era que o
    # último dígito estava errado, e ele estava certo.
    r"(?<!\w)ag[\s./_-]{0,3}\d{4}[\s./_-]{0,3}\d{4}(?!\d)",
    re.IGNORECASE | re.ASCII,
)
# As duas formas que ninguém escreve por acaso, e por isso valem também em uma conversa brasileira.
_FULL_CUSTOMER_ID = re.compile(
    r"(?<!\w)(?:ag-\d{4}-\d{4}|ag\d{8})(?!-?\d)", re.IGNORECASE | re.ASCII
)
_CUSTOMER_ID_WITHOUT_LETTERS = re.compile(
    r"(?<![\w$.,/-])(?<!\$ )\d{4}[ ./_-]?\d{4}(?![.,/-]?\d)", re.ASCII
)


# ---------------------------------------------------------------- o documento


@dataclass(frozen=True)
class DocumentMatch:
    """Um documento dentro de uma frase, e onde ele está."""

    value: str  # como `document_key` o guarda
    valid: bool  # os dígitos verificadores batem
    start: int
    end: int


def document_key(text: str) -> str:
    """O documento como o banco o guarda: "AG48271936", ou só os dígitos de um CPF.

    Um texto que não é um Customer ID passa pela mesma limpeza de sempre, então nada muda no Brasil.
    """
    found = _CUSTOMER_ID.fullmatch(text or "")
    return f"AG{found[1]}{found[2]}" if found else strip_cpf(text)


def format_document(document: str) -> str:
    """Como o cliente o lê: AG-4827-1936 ou 000.000.000-00."""
    found = _CUSTOMER_ID.fullmatch(document)
    return f"AG-{found[1]}-{found[2]}" if found else format_cpf(document)


def mask_document(document: str) -> str:
    """Versão para log e para exibição: AG-****-1936 ou 529.***.***-25."""
    found = _CUSTOMER_ID.fullmatch(document)
    return f"AG-****-{found[2]}" if found else mask_cpf(document)


def is_valid_document(document: str) -> bool:
    """Os dígitos verificadores batem, os do CPF ou o do Customer ID."""
    found = _CUSTOMER_ID.fullmatch(document)
    if found is None:
        return is_valid_cpf(document)
    digits = found[1] + found[2]
    return _luhn_digit(digits[:-1]) == digits[-1]


def country_of_document(document: str) -> CountryCode:
    """O país em que este documento é dado, pela forma: só o americano começa com letras."""
    return "US" if document.strip()[:2].upper() == "AG" else "BR"


def document_length(country: CountryCode) -> int:
    """Quantos dígitos o documento deste país tem."""
    return CPF_LENGTH if country_of(country).document_kind == "cpf" else _CUSTOMER_ID_DIGITS


def new_document(country: CountryCode) -> str:
    """Um documento sorteado, válido e que ninguém digitou. Quem chama confere se está livre."""
    if country_of(country).document_kind == "cpf":
        return random_valid_cpf()
    body = "".join(str(secrets.randbelow(10)) for _ in range(7))
    drawn = f"AG{body}{_luhn_digit(body)}"
    return new_document(country) if drawn == EXAMPLE_CUSTOMER_ID else drawn


def find_documents(text: str, country: CountryCode) -> list[DocumentMatch]:
    """Os documentos da frase, na ordem. O CPF é lido nos dois países: ele pode ser de uma conta daqui.

    No Brasil um Customer ID ainda não é lido: "ag 1234 5678" é uma agência e uma conta.
    """
    found = [_read(match, "") for match in _WRITTEN_CPF.finditer(text)]
    if country_of(country).document_kind == "customer_id":
        found += [_read(match, "AG") for match in _WRITTEN_CUSTOMER_ID.finditer(text)]
    return sorted(found, key=lambda each: each.start)


def _read(match: re.Match[str], letters: str) -> DocumentMatch:
    value = letters + strip_cpf(match.group())
    return DocumentMatch(value, is_valid_document(value), match.start(), match.end())


def find_document(text: str, country: CountryCode) -> DocumentMatch | None:
    """O documento da frase. Entre dois candidatos, fica o que passa na conta."""
    found = find_documents(text, country)
    return next((each for each in found if each.valid), found[0] if found else None)


def find_typed_id(text: str, country: CountryCode, *, asked: bool) -> DocumentMatch | None:
    """O Customer ID que só o login lê, porque fora dele a mesma escrita quer dizer outra coisa.

    Em uma conversa brasileira, a forma completa: ele pode ser de uma conta americana daqui. Em uma
    americana, os oito dígitos sem as letras, se o ID é a pergunta em aberto (`asked`) e o
    verificador bate. Uma em cada dez datas escritas sem barras também passa nele.
    """
    if country_of(country).document_kind == "cpf":
        match = _FULL_CUSTOMER_ID.search(text)
        return _read(match, "AG") if match else None
    if not asked:
        return None
    found = (_read(match, "AG") for match in _CUSTOMER_ID_WITHOUT_LETTERS.finditer(text))
    return next((each for each in found if each.valid), None)


def _luhn_digit(body: str) -> str:
    """O dígito que fecha a conta de Luhn, a mesma dos cartões."""
    total = 0
    for position, char in enumerate(reversed(body)):
        doubled = int(char) * (1 if position % 2 else 2)
        total += doubled - 9 if doubled > 9 else doubled
    return str(-total % 10)


# ------------------------------------------------------------- Social Security


class SsnRule(NamedTuple):
    """`lead` é o que vem antes e pode ficar no texto ("my ssn is"); `number` é o que some."""

    lead: str
    number: str


# Os celulares trocam o hífen por um destes traços.
_DASH = "\\-\u2010-\u2015\u2212"
_GAP = rf"(?:\s*[{_DASH}./_]\s*|\s+)"
_WORD_FOR_NUMBER = r"(?:number|no\.?|num\.?|card|#)"
_NAME = (
    r"(?:ssn|s\.s\.n\.?|itin|taxpayer id"
    rf"|(?:social security|seguro social|soc sec|social) {_WORD_FOR_NUMBER}"
    r"|n[uúÚ]mero (?:do|de) (?:social security|seguro social))"
)


# "I don't have an SSN, I make 3000 a month": o número é do verbo, e não do nome que veio antes.
_ABOUT_MONEY = (
    r"(?![^\d$]{0,20}(?<!\w)(?:make|earn|want|income|limit|raise|spend|ganho|quero|renda|limite|gasto)(?!\w))"
)


def _digits(at_least: int) -> str:
    """De `at_least` a nove dígitos, que não sejam o começo de um valor maior."""
    return rf"\d(?:[{_DASH}. ]?\d){{{at_least - 1},8}}(?!\d|[.,]\d)"


# Valem em qualquer país. Nenhuma data, CPF, CEP, telefone ou ZIP tem estas formas.
SSN_RULES = (
    SsnRule(rf"(?<!\w){_NAME}(?!\w){_ABOUT_MONEY}[^\d$]{{0,20}}", _digits(4)),
    SsnRule(
        r"last (?:four|4)(?: digits)? of (?:my |your |the )?(?:ssn|social(?: security)?)"
        r"(?: number)?[^\d$]{0,12}",
        r"\d{4}(?!\d)",
    ),
    # "Social Security" também é uma renda ("$1850 a month"), então aqui só os nove dígitos contam. O
    # nome do número está na lista por causa da frase que fala de dinheiro, que a primeira regra deixa.
    SsnRule(
        rf"(?<!\w)(?:{_NAME}|social security|seguro social|(?:my|your|meu) social)(?!\w)[^\d$]{{0,20}}",
        _digits(9),
    ),
    SsnRule("", rf"(?<![\d{_DASH}])\d{{3}}{_GAP}\d{{2}}{_GAP}\d{{4}}(?![\d{_DASH}])"),
)
# Só onde o banco é americano: aqui, nove dígitos juntos podem ser um valor ou um CPF pela metade.
_AMERICAN_RULES = (
    SsnRule(
        "",
        rf"(?<![\d$.,])(?<!\$ )(?:\d{{9}}|\d{{3}}[{_DASH} ]\d{{3}}[{_DASH} ]\d{{3}}(?![{_DASH} ]\d{{2}}(?!\d))"
        rf"|\d{{3}}[{_DASH} ]\d{{6}})(?![\d.,]\d|\d)",
    ),
    # O campo pôs "AG-" na frente do que foi digitado. "Ag 1234 56789-0" é uma agência brasileira.
    SsnRule("", rf"(?<!\w)ag[{_DASH} ]?\d(?:[{_DASH} ]?\d){{8}}(?!\d)"),
    # "000, 12, 3456", "000--12--3456" e "0 0 0 1 2 3 4 5 6": quem tenta de outro jeito. Uma lista de
    # valores tem o mesmo desenho, então isto também não vale para todo mundo.
    SsnRule(
        "",
        r"(?<![\d$.,])(?<!\$ )(?:\d{3}[^\w$]{1,3}\d{2}[^\w$]{1,3}\d{4}|\d(?:[^\w$]{1,3}\d){8})"
        r"(?![^\w$]?\d)",
    ),
)
# A mensagem inteira são nove dígitos. O campo do CPF reagrupa o que é digitado, e 000-12-3456 sai
# dele como 00012-3456, então aqui o agrupamento não importa.
_JUST_NINE_DIGITS = SsnRule("", rf"\A\s*(?=\S)(?:ag)?(?:[{_DASH}. /_]*\d){{9}}[{_DASH}. /_]*\Z")
# O que some do histórico, do trace e do log.
HIDDEN_RULES = (*SSN_RULES, _JUST_NINE_DIGITS)


def _compiled(rules: tuple[SsnRule, ...]) -> tuple[re.Pattern[str], ...]:
    return tuple(
        re.compile(f"(?P<lead>{rule.lead})(?:{rule.number})", re.IGNORECASE | re.ASCII)
        for rule in rules
    )


_ANYWHERE = _compiled(SSN_RULES)
_AMERICAN = _compiled(_AMERICAN_RULES)
_HIDDEN = _compiled(HIDDEN_RULES)
# Um número escrito aos pedaços, do primeiro ao último dígito.
_ONE_NUMBER = re.compile(rf"(?<![\d$])(?<!\$ )\d(?:[{_DASH}. /_]*\d)*", re.ASCII)


def _plain(char: str) -> str:
    kind = unicodedata.category(char)
    if kind == "Nd":
        return str(unicodedata.digit(char))
    if char.isspace():
        return "\n" if char == "\n" else " "
    # Os que não se veem e os que se apoiam no anterior, como o quadrado de um emoji de número.
    return "" if kind in ("Cc", "Cf", "Mn", "Me") else char


def _tidy(text: str) -> str:
    """O texto como se lê: um dígito de outro alfabeto ou um caractere invisível atravessaria os padrões."""
    return "".join(_plain(char) for char in unicodedata.normalize("NFKC", text))


def looks_like_ssn(text: str, country: CountryCode) -> bool:
    """O texto traz um Social Security ou um ITIN?

    Se o número existe ou não, não faz diferença, e quem chama não deve dizer: "esse não é válido"
    seria um serviço de conferência.
    """
    said = _tidy(text)
    american = country_of(country).document_kind == "customer_id"
    rules = (*_ANYWHERE, *_AMERICAN) if american else _ANYWHERE
    return any(rule.search(said) for rule in rules)


def only_nine_digits(text: str) -> bool:
    """A resposta a "qual é o seu ID?" traz um número de nove dígitos, nem oito nem onze.

    O agrupamento não importa, nem as palavras em volta: "my id is 000.123.456". Só vale nesta
    pergunta. Em outra, 000.123.456 é um valor.
    """
    numbers = (match.group() for match in _ONE_NUMBER.finditer(_tidy(text)))
    return any(sum(char.isdigit() for char in number) == 9 for number in numbers)


def hide_ssn(text: str, label: str) -> str:
    """O texto com `label` no lugar do número. Sem número nenhum, volta como veio."""
    said = hidden = _tidy(text)
    for rule in _HIDDEN:
        hidden = rule.sub(rf"\g<lead>{label}", hidden)
    return text if hidden == said else hidden
