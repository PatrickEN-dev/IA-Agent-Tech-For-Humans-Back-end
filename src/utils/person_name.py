"""Leitura do nome de uma pessoa a partir do que ela escreveu no chat.

"Qual é o seu nome?" recebe "meu nome é João Silva", "I'm John Smith", "quero ver meu limite" e
"1234 5678". O primeiro par é um nome com uma introdução na frente; o segundo não é nome, e
gravá-lo faria o banco chamar o cliente de "quero" em toda saudação.
"""

import re
import unicodedata

from src.country import get_country

MAX_WORD_LENGTH = 30

# Tiradas do começo da frase, na ordem: as longas antes das que são pedaço delas.
_LEAD_INS = re.compile(
    r"^(?:"
    r"(?:(?:oi|ola|olá|hi|hello|hey)[\s,!.]+)?"
    r"(?:"
    r"(?:o\s+)?meu\s+nome(?:\s+completo)?\s+(?:é|e|eh)\s*:?\s+|"
    r"aqui\s+(?:quem\s+fala\s+)?(?:é|eh)\s+(?:[oa]\s+)?|"
    r"é\s+(?:[oa]\s+)?|"
    r"(?:eu\s+)?me\s+chamo\s+|"
    r"(?:pode\s+)?me\s+chama(?:r)?\s+de\s+|"
    r"(?:eu\s+)?sou\s+(?:[oa]\s+)?|"
    r"nome(?:\s+completo)?\s*:\s*|"
    r"my\s+(?:full\s+)?name(?:\s+is|['’]s)\s*:?\s+|"
    r"(?:this|it)\s+is\s+|"
    r"it['’]s\s+|"
    r"(?:you\s+can\s+)?call\s+me\s+|"
    r"i\s*['’]\s*m\s+|"
    r"i\s+am\s+|"
    r"(?:full\s+)?name\s*:\s*"
    r")"
    r")",
    re.IGNORECASE,
)

# "Dona Maria Aparecida" virava "Prazer, Dona!". Só sai se ainda sobrar nome e sobrenome: "Seu
# Jorge" também é o nome de alguém.
_TITLE = re.compile(
    r"^(?:dona|seu|senhora?|srt?a?\.?|dra?\.?|mrs?\.?|ms\.?|miss|mister)\s+(?=\S+\s+\S)", re.IGNORECASE
)

# Palavras que aparecem em pedidos ao banco e não em nome de gente. Uma basta para recusar, então
# as que também são nome ficam de fora: "Seu" Jorge, Orson "Card", "Loan" Nguyen, "My" Tran,
# "Sim" Wong.
_NOT_A_NAME = frozenset(
    # português
    "quero queria gostaria preciso meu minha meus minhas limite credito aumentar aumento conta "
    "cadastro cadastrar cpf cep cancelar cancela cancele desistir voltar parar menu ajuda "
    "atendente cotacao dolar emprestimo cartao saldo score senha nao obrigado obrigada qual "
    "quanto como porque nome tenho posso pode fazer aqui voce voces quem abrir poupanca "
    "tudo prefiro isso "
    # inglês
    "want need would limit credit increase account signup cancel stop never help please what "
    "why not name exchange password thanks here you your who know don't dont can't open "
    "savings rather this that".split()
)

# Respostas inteiras que não são um nome, embora cada palavra delas possa ser parte de um.
_NOT_AN_ANSWER = frozenset(
    {
        "bom dia", "boa tarde", "boa noite", "sei la", "tanto faz", "sim claro", "com certeza", "ok beleza",
        "good morning", "good afternoon", "good evening", "good night", "no way", "yes sure",
        "yes of course", "of course", "no idea",
    }
)  # fmt: skip

# "John Smith III". Só em uma conta americana: no Brasil quem diz a geração é Neto ou Filho, e as
# letras soltas são um engano.
_GENERATION = re.compile(r"(?:ii|iii|iv)\.?", re.IGNORECASE)

# Continuam minúsculas no meio do nome: "Maria da Silva", "Ana e Souza".
_PARTICLES = frozenset("da de do das dos e di du del della van von der den la le y".split())


def _fold(word: str) -> str:
    decomposed = unicodedata.normalize("NFKD", word.lower())
    return "".join(char for char in decomposed if not unicodedata.combining(char))


def _is_name_word(word: str) -> bool:
    """Só letras de qualquer alfabeto, com apóstrofo ou hífen no meio e ponto na abreviação."""
    core = word.removesuffix(".")
    if not core or len(core) > MAX_WORD_LENGTH:
        return False
    parts = re.split(r"['’-]", core)
    return all(
        part and all(unicodedata.category(char)[0] in "LM" for char in part) for part in parts
    )


def _capitalize(word: str, position: int) -> str:
    if word != word.lower() and word != word.upper():
        # "McDonald" e "DiCaprio": quem misturou maiúsculas sabe como o nome dele se escreve.
        return word
    lowered = word.lower()
    if position > 0 and lowered in _PARTICLES:
        return lowered
    return re.sub(r"(^|['’-])(\w)", lambda m: m.group(1) + m.group(2).upper(), lowered)


def split_generation(words: list[str]) -> tuple[list[str], list[str]]:
    """As palavras do nome e o numeral do fim, já em maiúsculas, se há um."""
    american = get_country().document_kind == "customer_id"
    if not american or len(words) < 2 or not _GENERATION.fullmatch(words[-1]):
        return words, []
    return words[:-1], [words[-1].rstrip(".").upper()]


def strip_lead_in(text: str) -> str:
    """Tira a introdução: de "Meu nome é João Silva" sobra "João Silva"."""
    cleaned = " ".join(unicodedata.normalize("NFC", text or "").split())
    name = _LEAD_INS.sub("", cleaned, count=1).strip(" ,;!?")
    return _TITLE.sub("", name, count=1)


def parse_person_name(text: str) -> list[str] | None:
    """As palavras do nome, já com maiúsculas, ou `None` se aquilo não é um nome."""
    words, generation = split_generation(strip_lead_in(text).split())
    if len(words) > 1 and words[-1].endswith(".") and len(words[-1]) > 4:
        # Ponto final da frase, não abreviação ("Jr.", "S.").
        words[-1] = words[-1][:-1]
    if not words or not all(_is_name_word(word) for word in words):
        return None
    folded = [_fold(word).removesuffix(".").replace("’", "'") for word in words]
    if " ".join(folded) in _NOT_AN_ANSWER or any(word in _NOT_A_NAME for word in folded):
        return None
    return [*(_capitalize(word, position) for position, word in enumerate(words)), *generation]
