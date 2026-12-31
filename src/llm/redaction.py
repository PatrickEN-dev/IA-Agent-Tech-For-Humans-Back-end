"""Tira do texto o que identifica o cliente antes de ele sair do processo.

O modelo só precisa entender a intenção, e "meu cpf é [CPF_1], quero aumentar meu limite"
carrega a mesma intenção que o original. Por isso a troca é por uma etiqueta com o TIPO do
dado, não por asteriscos: o modelo ainda sabe que ali havia uma data ou um telefone.

Duas portas:

- `redact` é para o que vai ao provedor. Depois dela não sobra nenhum dígito, nem o valor
  pedido: classificar intenção não exige saber quanto.
- `mask_identity` é para o trace. Tira a identidade, mas mantém valores e scores, porque
  uma decisão de crédito explicada sem números não explica nada.

É redução, não garantia: um nome incomum, em minúsculas e fora de contexto, passa, e o
nome de uma rua também. A garantia para turnos de identidade é não chamar o modelo.
"""

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date

from src.country import get_country
from src.country.document import HIDDEN_RULES, is_valid_document
from src.nlu.text import remove_accents
from src.utils.cpf import is_valid_cpf

# Tipos que apontam para uma pessoa. NUMBER fica de fora: "2 filhos" não identifica ninguém.
IDENTITY_KINDS = frozenset(
    {"CPF", "SSN", "DATE", "CEP", "EMAIL", "PHONE", "CARD", "NAME", "ID", "SECRET"}
)


@dataclass(frozen=True)
class Redaction:
    text: str
    kinds: tuple[str, ...]

    @property
    def has_identity(self) -> bool:
        return any(kind in IDENTITY_KINDS for kind in self.kinds)


@dataclass(frozen=True)
class _Rule:
    """`prefix` é contexto que fica no texto ("meu nome é"); só `value` vira etiqueta."""

    kind: str
    value: str
    prefix: str = ""


_MONTHS = (
    "janeiro|fevereiro|mar[cç]o|abril|maio|junho|julho|agosto|setembro|outubro|novembro|dezembro"
    "|january|february|march|april|may|june|july|august|september|october|november|december"
    "|jan|fev|feb|mar|abr|apr|mai|jun|jul|ago|aug|set|sep|sept|out|oct|nov|dez|dec"
)
# "set 10" é inglês comum ("set 10 as my limit"); mês antes do dia só existe em inglês.
_MONTHS_BEFORE_DAY = (
    "january|february|march|april|may|june|july|august|september|october|november|december"
    "|jan|feb|mar|apr|jun|jul|aug|sept?|oct|nov|dec"
)
_DAY_WORDS = (
    "primeiro|um|dois|tr[eê]s|quatro|cinco|seis|sete|oito|nove|dez|onze|doze|treze|quatorze"
    "|catorze|quinze|dezesseis|dezessete|dezoito|dezenove|vinte(?:\\s+e\\s+\\w+)?"
    "|trinta(?:\\s+e\\s+um)?"
    "|first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|eleventh|twelfth"
    "|thirteenth|fourteenth|fifteenth|sixteenth|seventeenth|eighteenth|nineteenth"
    "|twentieth|thirtieth|(?:twenty|thirty)[\\s-](?:first|second|third|fourth|fifth|sixth"
    "|seventh|eighth|ninth)"
)
_YEAR_WORDS = (
    "(?:(?:e|and|de|of)\\s+)?(?:mil|novecentos|noventa|oitenta|setenta|sessenta|cinquenta"
    "|quarenta|trinta|vinte|dez|um|dois|tr[eê]s|quatro|cinco|seis|sete|oito|nove"
    "|nineteen|ninety|eighty|seventy|sixty|fifty|forty|thirty|twenty|thousand|two|ten"
    "|one|three|four|five|six|seven|eight|nine)"
)
_DAY = f"(?:\\d{{1,2}}(?:st|nd|rd|th|º|o)?|(?:{_DAY_WORDS}))"
# Só letra encerra o mês: o login aceita "1janeiro1990", e `\b` não separa letra de dígito.
_MONTH = rf"(?:{_MONTHS})(?![^\W\d_])"
_YEAR = f"(?:\\d{{2,4}}|{_YEAR_WORDS}(?:[\\s-]+{_YEAR_WORDS})*)"
# Documento ditado: "cinco dois nove..." ou em blocos, "quinhentos e vinte e nove...".
_DICTATED = (
    "(?:zero|um|uma|dois|duas|tr[eê]s|quatro|cinco|seis|meia|sete|oito|nove|dez|onze|doze"
    "|treze|quatorze|catorze|quinze|dezesseis|dezessete|dezoito|dezenove|vinte|trinta|quarenta"
    "|cinquenta|sessenta|setenta|oitenta|noventa|cem|cento|duzentos|trezentos|quatrocentos"
    "|quinhentos|seiscentos|setecentos|oitocentos|novecentos"
    "|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen"
    "|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy"
    "|eighty|ninety|hundred)"
)

_WORD = r"[^\W\d_][\w'’\-]*"
# Inicial maiúscula seguida de minúscula: "Maria" sim, "CLT" e "MEI" não.
_CAPITALIZED = r"(?-i:[A-ZÀ-Þ][a-zß-ÿ'’\-]+)"
_CAPITALIZED_NAME = rf"{_CAPITALIZED}(?:\s+(?:d[aeo]s?\s+)?{_CAPITALIZED}){{0,5}}"
# Depois do nome o cliente costuma emendar o pedido; estas palavras encerram o nome.
_NAME_STOP = (
    r"(?:e|and|cpf|quero|queria|preciso|gostaria|nasci|nascid[oa]|moro|tenho|com|para|pra"
    r"|i|i'm|want|need|would|born|my|meu|minha|but|mas"
    # Começo de pedido com maiúscula, como o teclado do celular escreve: "Oi, Quero...".
    r"|qual|quanto|como|posso|pode|voc[eê]|tudo|por|tchau|banco|aut[oô]nom[oa]"
    r"|what|what's|how|can|could|please|you|the|there|bye|thanks|obrigad[oa]|happy|not)\b"
)

_SHARED_RULES = (
    _Rule("SECRET", r"\S+", r"\b(?:senha|password|passcode|pin|cvv|cvc|token|c[oó]digo|code)\s*(?:é|eh|is|:|=)\s*"),
    _Rule(
        "EMAIL",
        r"[^\s@]{0,64}\s?@\s?[^\s@]*(?:\s\.\s?\w+)*"
        r"|\S{1,64}\s+arroba\s+\S+(?:\s+(?:ponto|dot)\s+\w+)*"
        # "at" sozinho é preposição; só com o "dot" depois vira endereço.
        r"|\S{1,64}\s+at\s+\S+(?:\s+dot\s+\w+)+"
        r"|[^\s\[(]{1,64}\s?[\[(]\s?(?:at|arroba)\s?[\])]\s?\S+",
    ),
)

# Antes das outras: 000-12-3456 sairia daqui como três números soltos, e o trace mostra números.
_SSN_RULES = tuple(_Rule("SSN", rule.number, rule.lead) for rule in HIDDEN_RULES)

# Só em uma conta americana: no Brasil, "ag 1234 5678" é uma agência e uma conta. Sem as letras, os
# oito dígitos separados também podem ser dois valores, e quem desempata é o verificador (`_refine`).
_CUSTOMER_ID_RULES = (
    _Rule("ID", r"(?<!\w)ag[\s\-]{0,3}\d{4}[\s\-]{0,3}\d{4}(?!\d)|(?<![\d$.,])\d{4}\s\d{4}(?![.,]?\d)"),
)

_NUMBERED_RULES = (
    _Rule("ID", r"(?<!\d)\d{2}\.?\d{3}\.?\d{3}/\d{4}-?\d{2}(?!\d)"),  # CNPJ
    _Rule("CARD", r"(?<!\d)(?:\d{4}[\s.\-]?){3}\d{1,7}(?!\d)|(?<!\d)\d{4}[\s.\-]\d{6}[\s.\-]\d{5}(?!\d)"),
    _Rule("CPF", r"(?<!\d)\d{3}[\s.\-]?\d{3}[\s.\-]?\d{3}[\s.\-/]?\d{2}(?!\d)|(?<!\d)\d(?:\s\d){10}(?!\d)"),
    _Rule(
        "DATE",
        r"(?<!\d)\d{1,2}\s?[/.\-]\s?\d{1,2}\s?[/.\-]\s?\d{2,4}(?!\d)"
        r"|(?<!\d)\d{4}[/.\-]\d{1,2}[/.\-]\d{1,2}(?!\d)"
        r"|(?<!\d)\d{1,2}\s\d{1,2}\s(?:19|20)\d{2}(?!\d)"
        r"|(?<!\d)\d{1,2}/\d{1,4}(?!\d)"
        rf"|(?<!\w){_DAY}[\s/\-]*(?:(?:de|of)\s+)?{_MONTH}\.?(?:[\s,/\-]*(?:(?:de|of)\s+)?{_YEAR}\b)?"
        rf"|\b(?:{_MONTHS_BEFORE_DAY})\.?\s+(?:the\s+)?{_DAY}\b(?:[\s,]+(?:of\s+)?{_YEAR}\b)?"
        rf"|\b{_MONTH}\.?\s+(?:de\s+|of\s+)?(?:19|20)\d{{2}}(?!\d)",
    ),
    _Rule("CEP", r"(?<!\d)\d{2}\.?\d{3}-\d{3}(?!\d)|(?<!\d)\d{5}\s\d{3}(?!\d)|(?<!\d)\d{8}(?!\d)"),
    _Rule(
        "PHONE",
        r"\+\d[\d\s().\-]{7,17}\d(?!\d)"
        r"|(?<!\d)0[3589]00[\s.\-]?\d{3,4}[\s.\-]?\d{3,4}(?!\d)"
        r"|(?:\(\d{2,3}\)\s?|(?<!\d)\d{2,3}[\s.\-])\d{4,5}[\s.\-]?\d{4}(?!\d)"
        r"|(?:\(\d{3}\)\s?|(?<!\d)\d{3}[\s.\-])\d{3}[\s.\-]\d{4}(?!\d)"
        # BA-2026-4382J3 é um protocolo nosso: o ano e quatro dígitos parecem um telefone.
        r"|(?<!\d)\d{5}[\s.\-]\d{4}(?!\d)|(?<!\d)(?<!\bBA-)(?<!\bAT-)\d{4}-\d{4}(?!\d)"
        r"|(?<!\d)\d{10}(?!\d)",
    ),
    _Rule("ID", r"(?<!\d)\d{1,2}\.\d{3}\.\d{3}-[\dxX](?!\w)|(?<!\d)\d{9,}(?!\d)"),
    _Rule("ID", rf"\b{_DICTATED}(?:[\s,\-]+(?:(?:e|and)\s+)?{_DICTATED}){{6,}}\b"),
    _Rule("NUMBER", r"\d+(?:[.,]\d+)*"),
)

# Só valem na saída para o provedor, onde trocar uma palavra a mais não custa nada.
_NAME_HINTS = (
    _Rule(
        "NAME",
        rf"{_WORD}(?:\s+(?!{_NAME_STOP}){_WORD}){{0,5}}",
        r"\b(?:meu nome(?: completo)?\s+(?:é|e|eh)|me chamo|me chamar? de"
        r"|my (?:full )?name(?:\s+is|'s|’s)"
        # "o nome da minha mãe é", "my mother's name is", "nome completo:".
        r"|nome(?:\s+\w+){0,4}?\s*(?:é|eh|:|=)|name(?:\s+\w+){0,3}?\s*(?:\bis|:|=))\s*",
    ),
    _Rule(
        "NAME",
        rf"(?!{_NAME_STOP}){_CAPITALIZED_NAME}",
        r"\b(?:sou(?: o| a)?|aqui (?:é|e)(?: o| a)?|i am|i['’]m|this is|call me"
        r"|ol[aá]|oi|hello|hi|hey|prazer|obrigad[oa]|thanks|thank you|bem-vind[oa]|welcome),?\s+",
    ),
    _Rule("NAME", rf"(?!{_NAME_STOP}){_CAPITALIZED_NAME}(?=[!.?]|$)", r",\s+"),
)

_ACCENTED = {
    "a": "aàáâãä",
    "c": "cç",
    "e": "eèéêë",
    "i": "iìíîï",
    "n": "nñ",
    "o": "oòóôõö",
    "u": "uùúûü",
}
_NAME_PARTICLES = frozenset({"de", "da", "do", "di", "du", "dos", "das"})
# Marca provisória de um nome conhecido: caractere de uso privado, que `_clean` tira da
# entrada e nenhuma regra abaixo casa com letra ou dígito.
_FIRST_MARK = 0xE000


def _clean(text: str) -> str:
    """Dígito de largura total vira dígito comum e caractere invisível ou de controle some.

    Sem isso, "529\u200b982..." ou "５２９..." atravessaria todos os padrões abaixo. E um
    substituto solto (categoria Cs) quebraria o envio: três deles abririam o disjuntor.
    """
    normalized = unicodedata.normalize("NFKC", text)
    return "".join(c for c in normalized if c in "\n\t" or unicodedata.category(c)[0] != "C")


def _spelling(part: str, *, capitalized: bool = False) -> str:
    """Padrão de um pedaço de nome, com ou sem acento e apóstrofo ("D'Ávila", "davila")."""
    classes = [_ACCENTED.get(char, char) for char in part.replace("'", "")]
    if capitalized:
        first, *rest = classes
        exact = [first.upper(), *(letters + letters.upper() for letters in rest)]
        return "(?-i:" + "".join(f"[{re.escape(letters)}]" for letters in exact) + ")"
    return "['’]?".join(f"[{re.escape(letters)}]" for letters in classes)


def _known_names(names: Iterable[str]) -> re.Pattern[str] | None:
    """Nome completo ou qualquer parte dele, com ou sem acento, junto ou separado."""
    whole: list[str] = []
    parts: set[str] = set()
    for name in names:
        plain = remove_accents(name or "").lower().replace("’", "'")
        pieces = [piece for piece in re.split(r"[\s\-]+", plain) if piece.strip("'")]
        if len(pieces) > 1:
            whole.append(r"[\s\-]+".join(_spelling(piece) for piece in pieces))
        parts.update(pieces)
    alternatives = whole + [
        # "Jô" e "Li" também são nome, mas "li" é verbo: parte curta só conta com maiúscula.
        _spelling(part, capitalized=len(part) < 3)
        for part in sorted(parts - _NAME_PARTICLES, key=len, reverse=True)
        if len(part) > 1
    ]
    if not alternatives:
        return None
    word = f"(?:{'|'.join(alternatives)})"
    return re.compile(
        rf"(?<!\w){word}(?:[\s._\-]*(?:d[aeo]s?\s+)?{word})*(?!\w)", re.IGNORECASE
    )


def _compile(rules: Iterable[_Rule]) -> tuple[re.Pattern[str], list[_Rule]]:
    """Uma alternância só, varrida uma vez: nenhuma regra relê a etiqueta que outra escreveu."""
    ordered = list(rules)
    pattern = "|".join(
        f"(?P<r{i}>(?P<p{i}>{rule.prefix})(?P<v{i}>{rule.value}))"
        for i, rule in enumerate(ordered)
    )
    return re.compile(pattern, re.IGNORECASE), ordered


_OUTBOUND = (*_SHARED_RULES, *_SSN_RULES, *_NAME_HINTS, *_NUMBERED_RULES)
# No trace, valor formatado precisa vencer CPF e telefone: "R$ 1.234.567,89" não é documento.
_TRACE = (
    *_SHARED_RULES,
    *_SSN_RULES,
    _Rule("NUMBER", r"(?:R\$|US\$|\$)\s?-?\d[\d.,]*"),
    *_NUMBERED_RULES,
)
_AMERICAN: dict[tuple[_Rule, ...], tuple[_Rule, ...]] = {
    rules: (*_CUSTOMER_ID_RULES, *rules) for rules in (_OUTBOUND, _TRACE)
}
_COMPILED: dict[tuple[_Rule, ...], tuple[re.Pattern[str], list[_Rule]]] = {
    rules: _compile(rules) for rules in (*_AMERICAN, *_AMERICAN.values())
}


def _refine(kind: str, value: str) -> str:
    """Onze ou oito dígitos colados são ambíguos; o conteúdo costuma desempatar."""
    digits = re.sub(r"\D", "", value)
    if kind == "ID" and re.fullmatch(r"\d{4}\s\d{4}", value) and not is_valid_document(f"AG{digits}"):
        return "NUMBER"
    if kind == "CPF" and value.isdigit() and not is_valid_cpf(digits) and digits[2] == "9":
        return "PHONE"
    if kind == "CEP" and value.isdigit():
        try:
            date(int(digits[4:]), int(digits[2:4]), int(digits[:2]))
        except ValueError:
            return "CEP"
        return "DATE" if digits[4:6] in {"19", "20"} else "CEP"
    return kind


def _apply(text: str, rules: tuple[_Rule, ...], names: Iterable[str], keep: frozenset[str]) -> Redaction:
    kinds: list[str] = []
    seen: dict[tuple[str, str], str] = {}
    totals: dict[str, int] = {}
    marks: dict[int, str] = {}

    def tag(kind: str, value: str) -> str:
        key = (kind, value.lower())
        if key not in seen:
            totals[kind] = totals.get(kind, 0) + 1
            seen[key] = f"[{kind}_{totals[kind]}]"
        kinds.append(kind)
        return seen[key]

    def mark_name(match: re.Match[str]) -> str:
        mark = _FIRST_MARK + len(marks)
        marks[mark] = tag("NAME", match.group())
        return chr(mark)

    def replace(match: re.Match[str]) -> str:
        # Toda alternativa do padrão é um grupo com nome (`r0`, `r1`...), então sempre há um.
        index = int(str(match.lastgroup)[1:])
        value = match.group(f"v{index}")
        kind = _refine(ordered[index].kind, value)
        return match.group() if kind in keep else match.group(f"p{index}") + tag(kind, value)

    # O nome conhecido sai antes, em um padrão pequeno: juntá-lo às regras fixas obrigaria a
    # recompilar todas elas (10 ms) no primeiro turno de cada cliente.
    cleaned = _clean(text)
    known = _known_names(names)
    if known:
        cleaned = known.sub(mark_name, cleaned)
    american = get_country().document_kind == "customer_id"
    pattern, ordered = _COMPILED[_AMERICAN[rules] if american else rules]
    return Redaction(pattern.sub(replace, cleaned).translate(marks), tuple(kinds))


def redact(text: str, names: Iterable[str] = ()) -> Redaction:
    """Versão do texto que pode ir para o provedor do modelo."""
    return _apply(text, _OUTBOUND, names, keep=frozenset())


def mask_identity(text: str, names: Iterable[str] = ()) -> str:
    """Versão do texto que pode aparecer no trace: sem identidade, com valores."""
    return _apply(text, _TRACE, names, keep=frozenset({"NUMBER"})).text
