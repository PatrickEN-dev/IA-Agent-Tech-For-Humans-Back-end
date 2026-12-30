"""Uma normalização só, usada por todos os comparadores.

Antes havia duas: o classificador trocava pontuação por espaço ("don't" virava "don t") e
os extratores não. A mesma frase cadastrada em uma lista funcionava em um lugar e nunca
no outro. Aqui existem três níveis, do mais fiel ao mais solto:

- `fold`     mesmo comprimento do original, então os índices continuam valendo;
- `clean`    para comparar frases: contrações abertas, sem hífen, sem pontuação;
- `clauses`  o mesmo que `clean`, mas uma oração por item.
"""

import re
import unicodedata
from collections.abc import Iterable
from functools import lru_cache

_QUOTES = "’‘‛´`ʼ′"
_DASHES = "‐‑‒–—―−"
# "nº 45" e "1º de maio" dependem do indicador ordinal; dobrado para "o" ele viraria a
# preposição "no" e o artigo "o".
_KEEP = "ºª°"


@lru_cache(maxsize=1024)
def _fold_char(char: str) -> str:
    if char in _QUOTES:
        return "'"
    if char in _DASHES:
        return "-"
    if char == "\n" or char in _KEEP:
        return char
    if char.isspace():
        return " "
    # "10²" dobrado viraria 102, e "½" não cabe em um caractere só.
    if unicodedata.category(char) == "No":
        return char
    base = "".join(c for c in unicodedata.normalize("NFKD", char) if not unicodedata.combining(c))
    folded = base.lower()
    # Só troca um por um: é o que mantém os índices alinhados com o texto original.
    return folded if len(folded) == 1 else char


def compose(text: str) -> str:
    """Forma composta (NFC): "a" + til combinado conta como uma letra só."""
    return unicodedata.normalize("NFC", text)


def fold(text: str) -> str:
    """Minúsculas, sem acento, aspas e traços retos. Preserva o comprimento de `compose`."""
    return "".join(_fold_char(char) for char in compose(text))


# ------------------------------------------------------------------ contrações

_IS_AFTER = r"that|it|he|she|what|who|where|when|how|why|there|here"

_CONTRACTIONS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(pattern), replacement)
    for pattern, replacement in (
        (r"\bcan't\b|\bcannot\b|\bcant\b", "can not"),
        (r"\bwon't\b|\bwont\b", "will not"),
        (r"\bshan't\b", "shall not"),
        (r"\bain't\b", "is not"),
        (r"\b(\w+)n't\b", r"\1 not"),
        (r"\b(do|does|did|is|was|are|have|has|would|should|could)nt\b", r"\1 not"),
        (r"\blet'?s\b", "let us"),
        (rf"\b({_IS_AFTER})'s\b", r"\1 is"),
        (r"\b(that|what)s\b", r"\1 is"),
        (r"\bi'?m\b", "i am"),
        (r"\b(\w+)'re\b", r"\1 are"),
        (r"\b(\w+)'ve\b|\b(i)ve\b", r"\1\2 have"),
        (r"\b(\w+)'ll\b", r"\1 will"),
        (r"\b(\w+)'d\b", r"\1 would"),
        # Possessivo ("my income's wrong", "my wife's salary"): sem isto sobrava um "s"
        # solto, que o classificador lia como a abreviação de "sim".
        (r"(\w)'s\b", r"\1"),
        (r"(\w)s'(?=\s|$)", r"\1s"),
    )
]

# Grafias de chat. Só formas que não existem como palavra no outro idioma.
_CHAT_SPELLING = {
    "naum": "nao", "vc": "voce", "vcs": "voces", "pra": "para", "pro": "para o", "pras": "para as",
    "pros": "para os", "ta": "esta", "tava": "estava", "kd": "cade", "obg": "obrigado",
    "brigado": "obrigado", "brigada": "obrigada", "vlw": "valeu", "blz": "beleza",
    "pfv": "por favor", "tb": "tambem", "tbm": "tambem", "hj": "hoje",
    "qto": "quanto", "qnto": "quanto", "qnt": "quanto", "limiti": "limite",
    "kero": "quero", "qro": "quero", "almentar": "aumentar", "almenta": "aumenta",
    "almento": "aumento",
    "q": "que", "oq": "o que", "msm": "mesmo", "vdd": "verdade", "agr": "agora", "dps": "depois",
    "mt": "muito", "mto": "muito", "mta": "muita", "td": "tudo", "ngm": "ninguem", "gnt": "gente",
    "qd": "quando", "qdo": "quando", "cmg": "comigo", "obgd": "obrigado", "obgda": "obrigada",
    "pfvr": "por favor", "presiza": "precisa", "presizo": "preciso", "cadasto": "cadastro",
    "thx": "thanks", "thnx": "thanks", "pls": "please", "plz": "please",
    "idk": "i do not know", "dunno": "do not know",
    "u": "you", "ur": "your", "wanna": "want to", "gonna": "going to", "gotta": "got to",
    "gimme": "give me", "nevermind": "never mind", "yep": "yes", "yup": "yes",
    "lemme": "let me", "cuz": "because", "coz": "because", "abt": "about",
    "wat": "what", "acct": "account", "pwd": "password", "yall": "you", "nvm": "never mind",
    # Inglês da África Ocidental, comum em mensagens de banco.
    "dey": "is", "wetin": "what", "abeg": "please",
}  # fmt: skip

# As palavras de que uma regra depende, escritas com pressa no celular. Duas letras trocadas ("limti",
# "waht") ou uma a menos nas longas ("increse"): sem isto a frase inteira caía no menu.
_OFTEN_MISTYPED = (
    "limit increase credit score raise exchange interview profile dollar account please what want"
    " request cancel delete denied approve balance thanks update decrease"
).split()
_LONG_ENOUGH_TO_LOSE_A_LETTER = 6
# O que a troca produz e já é outra palavra, ou um nome, em um dos dois idiomas.
_REAL_WORDS = frozenset("arise rise rais canel cance aprove delet pleas cancle hanks tanks thank updat dolar".split())


def _slips(word: str) -> set[str]:
    swapped = {word[:i] + word[i + 1] + word[i] + word[i + 2 :] for i in range(len(word) - 1)}
    long = len(word) >= _LONG_ENOUGH_TO_LOSE_A_LETTER
    shorter = {word[:i] + word[i + 1 :] for i in range(1, len(word) - 1)} if long else set()
    return (swapped | shorter) - {word} - _REAL_WORDS


MISTYPED = {slip: word for word in _OFTEN_MISTYPED for slip in _slips(word)} | {
    "limt": "limit", "limmit": "limit", "scor": "score", "scre": "score", "crdit": "credit", "credt": "credit",
    "cancle": "cancel", "yse": "yes", "eys": "yes", "teh": "the", "humna": "human", "huamn": "human",
}  # fmt: skip

_WORD = re.compile(r"[^\W_]+")
# "Simmm", "obrigadooo", "yesss": a letra repetida é ênfase, não outra palavra.
_STRETCHED = re.compile(r"([^\W\d_])\1{2,}")
_NAO_ABBREVIATED = re.compile(
    r"\bn (?=(?:quero|sei|tenho|preciso|precisa|entendi|devo|vou|e|foi|da|consigo|recebi)\b)"
    # "agora n": em português a negação também fecha a frase.
    r"|(?<=agora )n$|(?<=quero )n$|(?<=hoje )n$|(?<=ou )n$|(?<=ainda )n$|(?<=precisa )n$"
)
# "agora eu to fixado": sem acento, só o "eu" da frente diz que não é a preposição inglesa.
_ESTOU_WITHOUT_ACCENT = re.compile(r"\beu to\b")


def _spell_out(folded: str) -> str:
    # "tô" sem acento é a preposição inglesa "to": só o texto original distingue os dois.
    for pattern, replacement in _CONTRACTIONS:
        folded = pattern.sub(replacement, folded)
    return folded


def _mark_accented_forms(text: str) -> str:
    text = re.sub(r"\b[Tt][ôÔ]\b", "estou", compose(text))
    return re.sub(r"\b[ñÑ]\b", "nao", text)


def clean(text: str) -> str:
    """Forma para comparar com frases do léxico.

    "I don’t want it!" -> "i do not want it"; "Tô com quanto?" -> "estou com quanto".
    """
    folded = _spell_out(_STRETCHED.sub(r"\1", fold(_mark_accented_forms(text))))
    said = (MISTYPED.get(word, word) for word in _WORD.findall(folded))
    words = [_CHAT_SPELLING.get(word, word) for word in said]
    joined = _ESTOU_WITHOUT_ACCENT.sub("eu estou", " ".join(words))
    return _NAO_ABBREVIATED.sub(lambda m: "nao " if m.group().endswith(" ") else "nao", joined)


# "Ta" é "obrigado" no Reino Unido, e "ta ta" é "tchau". Em português os dois são "tá", que aceita
# uma proposta: por isso só a conversa em inglês lê assim, e só quando a mensagem é isso e mais nada.
_BRITISH_THANKS = re.compile(
    r"(?:(?:ok|okay|oh|ah|cool|great|lovely|brilliant|no|nah|yes|yeah),? )?ta"
    r"(?:,? (?:very much|muchly|mate|love|pal|x+|for (?:that|this|your help|the help)))?[\s.!]*",
    re.IGNORECASE,
)
_BRITISH_GOODBYE = re.compile(r"(?:(?:ok|okay|right),? )?ta[\s-]?ta(?: for now)?[\s.!]*", re.IGNORECASE)
_TA = re.compile(r"\bta\b", re.IGNORECASE)
# "What's me limit?", "raise me limit": o "me" possessivo de Newcastle, Dublin e Kingston.
_ME_LIMIT = re.compile(r"(?<!give )(?<!to )\bme (?=(?:credit |card )?(?:limit|score)\b)", re.IGNORECASE)


def british(text: str) -> str:
    """ "Ta, mate" vira "thanks, mate", e "ta ta" vira "bye"."""
    if _BRITISH_GOODBYE.fullmatch(text):
        return "bye"
    text = _TA.sub("thanks", text) if _BRITISH_THANKS.fullmatch(text) else text
    return _ME_LIMIT.sub("my ", text)


def as_oneself(text: str, full_name: str) -> str:
    """ "Raise Camila's limit", dito pela própria Camila, é sobre o limite dela.

    Na demonstração quem escreve entrou como a cliente e a chama pelo nome. Só valem os nomes dela,
    juntos: "Camila's friend's limit" e "o limite da Camila Prado", de outra família, são de outros.
    """
    if not full_name:
        return text
    first, *others = map(re.escape, full_name.split())
    name = rf"\b{first}(?: (?:{'|'.join(others)}))*" if others else rf"\b{first}"
    about = r"(?:limite?|score|credit|crédito|credito|card|cartão|cartao)\b"
    text = re.sub(rf"{name}['’]s (?=(?:\w+ )?{about})", "my ", text, flags=re.IGNORECASE)
    another = r"(?-i:(?! [A-ZÀ-Ý]))"
    return re.sub(rf"({about}) d[aeo] {name}\b{another}", r"\1", text, flags=re.IGNORECASE)


# Vírgula e ponto só separam orações quando não estão no meio de um número.
_CLAUSE_BREAK = re.compile(
    r"[;!?\n()]+|,(?!\d)|(?<!\d),|\.(?!\d)|(?<!\d)\.|:(?!\d)"
    r"|\s-\s|\s(?=(?:mas|porem|contudo|but|however|though)\s)|\s(?=so que\s)"
)


def marked_clauses(text: str) -> list[tuple[str, bool]]:
    """Cada oração e se ela termina em "?". A interrogação é da oração, não da mensagem:
    "tem um telefone? prefiro explicar do limite falando" não pergunta do limite."""
    folded = fold(_mark_accented_forms(text))
    found, start = [], 0
    for mark in (*_CLAUSE_BREAK.finditer(folded), None):
        end = mark.start() if mark else len(folded)
        if clause := clean(folded[start:end]):
            found.append((clause, mark is not None and "?" in mark.group()))
        start = mark.end() if mark else end
    return found


def clauses(text: str) -> list[str]:
    """Orações do texto, cada uma já passada por `clean`. Vazias ficam de fora."""
    return [clause for clause, _ in marked_clauses(text)]


# ------------------------------------------------------------------ utilidades


def remove_accents(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def normalize_text(text: str) -> str:
    """Minúsculas, sem acento, espaços colapsados. Mantém a pontuação."""
    return re.sub(r"\s+", " ", remove_accents(text.lower().strip()))


# Abaixo disto o plural automático cria outra palavra: "hi" casava com "his".
_MIN_LENGTH_FOR_PLURAL = 4


def contains_word(normalized_text: str, phrase: str) -> bool:
    """Verifica se `phrase` aparece como palavra(s) inteira(s) no texto já normalizado.

    Evita falsos positivos de substring ("um" em "aumentar", "ha" em "tchau"). Aceita
    plural simples em palavras de quatro letras ou mais ("limite" casa com "limites").
    """
    if not normalized_text or not phrase:
        return False
    plural = "s?" if len(phrase) >= _MIN_LENGTH_FOR_PLURAL else ""
    return re.search(rf"(?<!\w){re.escape(phrase)}{plural}(?!\w)", normalized_text) is not None


def contains_any(normalized_text: str, phrases: Iterable[str]) -> bool:
    return any(contains_word(normalized_text, phrase) for phrase in phrases)


def has_digits(text: str) -> bool:
    return any(char.isdigit() for char in text)


def count_digits(text: str) -> int:
    return sum(1 for char in text if char.isdigit())
