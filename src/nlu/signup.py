"""O que um visitante diz antes de ter conta, nos dois idiomas.

O caminho de quem não tem CPF só abria com uma frase em português, justamente para o
visitante que menos chance tem de ter um. No sentido contrário, "já tenho cadastro" abria
um cadastro novo e "quero cancelar" virava o nome da pessoa.
"""

import re

from src.nlu import lexicon
from src.nlu.control import control
from src.nlu.fields import extract_cpf
from src.nlu.text import clauses, clean, count_digits, fold

_REQUEST = lexicon.alternatives(lexicon.SIGNUP_REQUEST)
_ALREADY = lexicon.alternatives(lexicon.ALREADY_CUSTOMER)
_REFUSED = lexicon.alternatives(
    r"nao (?:quero|preciso|vou|desejo)(?: \w+){0,2}|(?:do not|not) (?:want|need|going)(?: \w+){0,2}"
)
_GENERATE = lexicon.alternatives(lexicon.GENERATE_CPF)
_DO_NOT_GENERATE = lexicon.alternatives(
    r"(?:nao|not) (?:precisa |need to )?(?:gera|gere|gerar|inventa|inventar|generate|invent|make|pick)"
)
_SKIP = re.compile(rf"(?:{lexicon.SKIP_ANSWER})(?: .*)?")

_CEP_DIGITS = 8

_GREETING = re.compile(r"^\W*(?:oi|ola|hi|hello|hey)\b[\s,.!]+(?=\w)", re.IGNORECASE)
_LEAD_IN = re.compile(rf"^\W*(?:{lexicon.NAME_LEAD_INS})\s+", re.IGNORECASE)
_LONGEST_ABBREVIATION = len("Jr.")
_NAME = re.compile(r"[^\W\d_]+(?:['’.\-][^\W\d_]+)*\.?")


def is_existing_customer(text: str) -> bool:
    """ "já tenho cadastro", "I already have an account"."""
    return any(_ALREADY.search(clause) for clause in clauses(text))


def wants_signup(text: str) -> bool:
    """Quer abrir uma conta. Um CPF na mensagem, ou "já sou cliente", dizem que não."""
    if extract_cpf(text) or is_existing_customer(text):
        return False
    return any(
        _REQUEST.search(clause) and not _REFUSED.search(clause) for clause in clauses(text)
    )


def wants_generated_cpf(text: str) -> bool:
    return any(
        _GENERATE.search(clause) and not _DO_NOT_GENERATE.search(clause)
        for clause in clauses(text)
    )


def wants_to_skip(text: str) -> bool:
    """Resposta a uma pergunta opcional (o CEP): pular, não quero, skip."""
    if count_digits(text) >= _CEP_DIGITS:
        return False  # "não, meu cep é 01310-100" corrige, não pula
    parts = clauses(text)
    return bool(parts) and _SKIP.fullmatch(parts[0]) is not None


def _capitalised(word: str, *, first: bool) -> str:
    if fold(word) in lexicon.NAME_PARTICLES and not first:
        return word.lower()
    # "McDonald" já veio escrito por quem sabe; só arruma o que veio todo igual.
    return word if word[1:] != word[1:].lower() and not word.isupper() else word.capitalize()


def extract_name(text: str) -> str | None:
    """O nome da pessoa, sem o "meu nome é" da frente. `None` quando não é um nome.

    Comando, pergunta, número e emoji não são nomes: "never mind" virava "Prazer, never!".
    """
    if control(text) is not None:
        return None
    greeting = _GREETING.match(fold(text))
    first_line = re.split(r"[,;!?\n]", text[greeting.end() :] if greeting else text.strip())[0]
    lead = _LEAD_IN.match(fold(first_line))
    name = first_line[lead.end() :] if lead else first_line
    words = _NAME.findall(name)
    if not words or re.sub(r"\s+", " ", name).strip(" .") != " ".join(words).strip(" ."):
        return None
    if any(clean(word) in lexicon.NOT_IN_A_NAME for word in words):
        return None
    # O ponto fica nas iniciais ("J. R. Tolkien") e sai do fim da frase ("Maria Silva.").
    if len(words[-1]) > _LONGEST_ABBREVIATION:
        words[-1] = words[-1].rstrip(".")
    return " ".join(_capitalised(word, first=i == 0) for i, word in enumerate(words))
