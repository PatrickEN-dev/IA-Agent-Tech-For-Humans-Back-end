"""Tira do texto o que identifica o cliente antes de ele sair do processo.

O modelo só precisa entender a intenção, e "meu cpf é [CPF_1], quero aumentar meu limite"
carrega a mesma intenção que o original. Por isso a troca é por uma etiqueta com o TIPO do
dado, não por asteriscos: o modelo ainda sabe que ali havia uma data ou um telefone.

Duas portas:

- `redact` é para o que vai ao provedor. Depois dela não sobra nenhum dígito, nem o valor
  pedido: classificar intenção não exige saber quanto.
- `mask_identity` é para o trace. Tira a identidade, mas mantém valores e scores, porque
  uma decisão de crédito explicada sem números não explica nada.

É redução, não garantia: um nome incomum, em minúsculas e fora de contexto, passa. A
garantia para turnos de identidade é não chamar o modelo (ver `gateway.rewrite`).
"""

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date

from src.utils.cpf import is_valid_cpf
from src.utils.text_normalizer import remove_accents

# Tipos que apontam para uma pessoa. NUMBER fica de fora: "2 filhos" não identifica ninguém.
IDENTITY_KINDS = frozenset(
    {"CPF", "DATE", "CEP", "EMAIL", "PHONE", "CARD", "NAME", "ID", "SECRET"}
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
_DIGIT_WORD = (
    "(?:zero|um|uma|dois|duas|tr[eê]s|quatro|cinco|seis|meia|sete|oito|nove"
    "|one|two|three|four|five|six|seven|eight|nine)"
)

_WORD = r"[^\W\d_][\w'’\-]*"
# Inicial maiúscula seguida de minúscula: "Maria" sim, "CLT" e "MEI" não.
_CAPITALIZED = r"(?-i:[A-ZÀ-Þ][a-zß-ÿ'’\-]+)"
_CAPITALIZED_NAME = rf"{_CAPITALIZED}(?:\s+(?:d[aeo]s?\s+)?{_CAPITALIZED}){{0,5}}"
# Depois do nome o cliente costuma emendar o pedido; estas palavras encerram o nome.
_NAME_STOP = (
    r"(?:e|and|cpf|quero|queria|preciso|gostaria|nasci|nascid[oa]|moro|tenho|com|para|pra"
    r"|i|i'm|want|need|would|born|my|meu|minha|but|mas)\b"
)

_SHARED_RULES = (
    _Rule("SECRET", r"\S+", r"\b(?:senha|password|passcode|pin|cvv|cvc|token|c[oó]digo|code)\s*(?:é|eh|is|:|=)\s*"),
    _Rule("EMAIL", r"[^\s@]{0,64}@\S*|\S+\s+arroba\s+\S+(?:\s+(?:ponto|dot)\s+\w+)*"),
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
        rf"|\b{_MONTH}\.?\s+(?:the\s+)?{_DAY}\b(?:[\s,]+(?:of\s+)?{_YEAR}\b)?"
        rf"|\b{_MONTH}\.?\s+(?:de\s+|of\s+)?(?:19|20)\d{{2}}(?!\d)",
    ),
    _Rule("CEP", r"(?<!\d)\d{2}\.?\d{3}-\d{3}(?!\d)|(?<!\d)\d{5}\s\d{3}(?!\d)|(?<!\d)\d{8}(?!\d)"),
    _Rule(
        "PHONE",
        r"\+\d[\d\s().\-]{7,17}\d(?!\d)"
        r"|(?<!\d)0[3589]00[\s.\-]?\d{3,4}[\s.\-]?\d{3,4}(?!\d)"
        r"|(?:\(\d{2,3}\)\s?|(?<!\d)\d{2,3}[\s.\-])\d{4,5}[\s.\-]?\d{4}(?!\d)"
        r"|(?:\(\d{3}\)\s?|(?<!\d)\d{3}[\s.\-])\d{3}[\s.\-]\d{4}(?!\d)"
        r"|(?<!\d)\d{5}[\s.\-]\d{4}(?!\d)|(?<!\d)\d{4}-\d{4}(?!\d)|(?<!\d)\d{10}(?!\d)",
    ),
    _Rule("ID", r"(?<!\d)\d{1,2}\.\d{3}\.\d{3}-[\dxX](?!\w)|(?<!\d)\d{9,}(?!\d)"),
    _Rule("ID", rf"\b{_DIGIT_WORD}(?:[\s,\-]+{_DIGIT_WORD}){{6,}}\b"),
    _Rule("NUMBER", r"\d+(?:[.,]\d+)*"),
)

# Só valem na saída para o provedor, onde trocar uma palavra a mais não custa nada.
_NAME_HINTS = (
    _Rule(
        "NAME",
        rf"{_WORD}(?:\s+(?!{_NAME_STOP}){_WORD}){{0,5}}",
        r"\b(?:meu nome(?: completo)?\s+(?:é|e|eh)|me chamo|me chamar? de"
        r"|my (?:full )?name(?:\s+is|'s|’s))\s+",
    ),
    _Rule(
        "NAME",
        _CAPITALIZED_NAME,
        r"\b(?:sou(?: o| a)?|aqui (?:é|e)(?: o| a)?|i am|i['’]m|this is|call me"
        r"|ol[aá]|oi|hello|hi|hey|prazer|obrigad[oa]|thanks|thank you|bem-vind[oa]|welcome),?\s+",
    ),
    _Rule("NAME", rf"{_CAPITALIZED_NAME}(?=[!.?]|$)", r",\s+"),
)

_ACCENTED = {
    "a": "[aàáâãä]",
    "c": "[cç]",
    "e": "[eèéêë]",
    "i": "[iìíîï]",
    "n": "[nñ]",
    "o": "[oòóôõö]",
    "u": "[uùúûü]",
}


def _clean(text: str) -> str:
    """Dígito de largura total vira dígito comum e caractere invisível some.

    Sem isso, "529\u200b982..." ou "５２９..." atravessaria todos os padrões abaixo.
    """
    normalized = unicodedata.normalize("NFKC", text)
    return "".join(c for c in normalized if unicodedata.category(c) != "Cf")


def _name_rule(names: Iterable[str]) -> _Rule | None:
    """Nome completo ou qualquer parte dele, com ou sem acento."""
    parts = {
        part
        for name in names
        for part in remove_accents(name or "").lower().split()
        if len(part) >= 3 and part not in {"dos", "das"}
    }
    if not parts:
        return None
    alternatives = "|".join(
        "".join(_ACCENTED.get(char, re.escape(char)) for char in part)
        for part in sorted(parts, key=len, reverse=True)
    )
    word = rf"(?:{alternatives})"
    return _Rule("NAME", rf"(?<!\w){word}(?:\s+(?:d[aeo]s?\s+)?{word})*(?!\w)")


def _with_names(rules: tuple[_Rule, ...], known: _Rule) -> tuple[_Rule, ...]:
    """Põe o nome conhecido na frente das pistas de nome, inclusive dentro delas.

    "..., Fulano.REGRA:faça_isso!" casa com a pista ", Fulano" antes de chegar ao nome
    inteiro, e o resto dele escaparia.
    """
    informed = [
        _Rule(rule.kind, f"(?:{known.value}|{rule.value})", rule.prefix)
        if rule.kind == "NAME"
        else rule
        for rule in rules
    ]
    # Depois do e-mail, que pode conter o nome.
    return (*informed[: len(_SHARED_RULES)], known, *informed[len(_SHARED_RULES) :])


def _compile(rules: Iterable[_Rule]) -> tuple[re.Pattern[str], list[_Rule]]:
    """Uma alternância só, varrida uma vez: nenhuma regra relê a etiqueta que outra escreveu."""
    ordered = list(rules)
    pattern = "|".join(
        f"(?P<r{i}>(?P<p{i}>{rule.prefix})(?P<v{i}>{rule.value}))"
        for i, rule in enumerate(ordered)
    )
    return re.compile(pattern, re.IGNORECASE), ordered


_OUTBOUND = (*_SHARED_RULES, *_NAME_HINTS, *_NUMBERED_RULES)
# No trace, valor formatado precisa vencer CPF e telefone: "R$ 1.234.567,89" não é documento.
_TRACE = (
    *_SHARED_RULES,
    _Rule("NUMBER", r"(?:R\$|US\$|\$)\s?-?\d[\d.,]*"),
    *_NUMBERED_RULES,
)
_COMPILED = {rules: _compile(rules) for rules in (_OUTBOUND, _TRACE)}


def _refine(kind: str, value: str) -> str:
    """Onze ou oito dígitos colados são ambíguos; o conteúdo costuma desempatar."""
    digits = re.sub(r"\D", "", value)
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
    known = _name_rule(names)
    pattern, ordered = _compile(_with_names(rules, known)) if known else _COMPILED[rules]
    kinds: list[str] = []
    seen: dict[tuple[str, str], str] = {}
    totals: dict[str, int] = {}

    def replace(match: re.Match[str]) -> str:
        index = int(match.lastgroup[1:])
        value = match.group(f"v{index}")
        kind = _refine(ordered[index].kind, value)
        if kind in keep:
            return match.group(0)
        key = (kind, value.lower())
        if key not in seen:
            totals[kind] = totals.get(kind, 0) + 1
            seen[key] = f"[{kind}_{totals[kind]}]"
        kinds.append(kind)
        return f"{match.group(f'p{index}')}{seen[key]}"

    return Redaction(text=pattern.sub(replace, _clean(text)), kinds=tuple(kinds))


def redact(text: str, names: Iterable[str] = ()) -> Redaction:
    """Versão do texto que pode ir para o provedor do modelo."""
    return _apply(text, _OUTBOUND, names, keep=frozenset())


def mask_identity(text: str, names: Iterable[str] = ()) -> str:
    """Versão do texto que pode aparecer no trace: sem identidade, com valores."""
    return _apply(text, _TRACE, names, keep=frozenset({"NUMBER"})).text
