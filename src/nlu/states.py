"""O estado americano em que a pessoa mora: "Oregon", "OR", "Portland, OR 97205", "Carolina do Norte".

É uma lista fechada, então mora no código: não há serviço para consultar nem tabela para envelhecer. O
cuidado é com as siglas que também são palavras. "Ok", "hi", "in", "or" e "me" são respostas comuns
em inglês e são Oklahoma, Havaí, Indiana, Oregon e Maine: escritas assim, voltam como pergunta.
"""

import re
from dataclasses import dataclass, replace

from src.nlu.text import clauses, clean

STATES = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California",
    "CO": "Colorado", "CT": "Connecticut", "DE": "Delaware", "DC": "District of Columbia",
    "FL": "Florida", "GA": "Georgia", "HI": "Hawaii", "ID": "Idaho", "IL": "Illinois",
    "IN": "Indiana", "IA": "Iowa", "KS": "Kansas", "KY": "Kentucky", "LA": "Louisiana",
    "ME": "Maine", "MD": "Maryland", "MA": "Massachusetts", "MI": "Michigan", "MN": "Minnesota",
    "MS": "Mississippi", "MO": "Missouri", "MT": "Montana", "NE": "Nebraska", "NV": "Nevada",
    "NH": "New Hampshire", "NJ": "New Jersey", "NM": "New Mexico", "NY": "New York",
    "NC": "North Carolina", "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma", "OR": "Oregon",
    "PA": "Pennsylvania", "RI": "Rhode Island", "SC": "South Carolina", "SD": "South Dakota",
    "TN": "Tennessee", "TX": "Texas", "UT": "Utah", "VT": "Vermont", "VA": "Virginia",
    "WA": "Washington", "WV": "West Virginia", "WI": "Wisconsin", "WY": "Wyoming",
}  # fmt: skip
# Os que mudam de nome em português, e a capital do jeito que se fala. Sem acento, como `clean` deixa.
_OTHER_NAMES = {
    "washington dc": "DC", "distrito de columbia": "DC", "havai": "HI", "luisiana": "LA",
    "pensilvania": "PA", "nova york": "NY", "nova iorque": "NY", "nova jersey": "NJ",
    "novo mexico": "NM", "carolina do norte": "NC", "carolina do sul": "SC",
    "dakota do norte": "ND", "dakota do sul": "SD", "virginia ocidental": "WV",
}  # fmt: skip
_BY_NAME = {clean(name): code for code, name in STATES.items()} | _OTHER_NAMES
_NAME = re.compile(rf"(?<!\w)(?:{'|'.join(sorted(_BY_NAME, key=len, reverse=True))})(?!\w)")
# "LA" quase sempre é Los Angeles, então nem em maiúsculas dispensa a pergunta.
_ALSO_WORDS = frozenset("DE HI ID IN LA ME NE OH OK OR".split())

# "W. Virginia" sem isto era a Virgínia, que é outro estado.
_COMPASS = {"n": "North", "s": "South", "w": "West"}
_SHORT_COMPASS = re.compile(r"\b([nsw])\.?\s+(?=(?:carolina|dakota|virginia)\b)", re.IGNORECASE)
_WITH_DOTS = re.compile(r"\b([A-Za-z])\.\s?([A-Za-z])\b\.?")
# A sigla fecha a frase, e o ZIP pode vir depois dela.
_CODE_AT_THE_END = re.compile(
    r"(?P<before>^|,\s*|\b(?:in|from|is|it's|em|no|na|do|de)\s+|\s)(?P<code>[A-Za-z]{2})"
    r"(?:,?\s+\d{5}(?:-\d{4})?)?[\s.!]*$"
)
_NOT = re.compile(r"(?<!\w)(?:not|never|nao|nunca)(?!\w)")
_ZIP = re.compile(r"(?<![\d$.,-])\d{5}(?:\s?-\s?\d{4}|\s\d{4})?(?![\d-])")


@dataclass(frozen=True)
class StateMatch:
    code: str
    # Falso: a mesma resposta também pode não falar de estado nenhum. Perguntar antes de gravar.
    sure: bool = True

    @property
    def name(self) -> str:
        return STATES[self.code]


def extract_state(text: str) -> StateMatch | None:
    """O estado da resposta. Só para quem acabou de perguntar: Virginia e Georgia também são nomes."""
    written = _SHORT_COMPASS.sub(lambda short: f"{_COMPASS[short[1].lower()]} ", text)
    written = _WITH_DOTS.sub(r"\1\2", written)
    code = _code(written)
    if code is not None and code.sure:
        return code
    return _named(written) or code


def _code(text: str) -> StateMatch | None:
    match = _CODE_AT_THE_END.search(text)
    if match is None or match["code"].upper() not in STATES:
        return None
    code = match["code"].upper()
    if code not in _ALSO_WORDS:
        return StateMatch(code)
    # Quem escreve a frase inteira em maiúsculas não destacou a sigla.
    shouting = text.isupper() and match["before"] != ""
    if match["code"].isupper() and not shouting and code != "LA":
        return StateMatch(code)
    return StateMatch(code, sure=False) if match["before"] != " " else None


def _named(text: str) -> StateMatch | None:
    found = [
        _BY_NAME[match.group()]
        for clause in clauses(text)
        for match in _NAME.finditer(clause)
        if not _NOT.search(clause[: match.start()])
    ]
    if not found:
        return None
    # "Saí do Texas e vim para o Oregon": quase sempre o último, e ainda assim é melhor perguntar.
    last = StateMatch(found[-1])
    return last if len(set(found)) == 1 else replace(last, sure=False)


def gives_a_zip(text: str) -> bool:
    """Veio um ZIP, que serviria para descobrir o estado e diz mais do que é preciso."""
    return _ZIP.search(text) is not None
