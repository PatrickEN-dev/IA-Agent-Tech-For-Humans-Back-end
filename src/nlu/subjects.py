"""Dois assuntos na mesma mensagem: "qual meu limite e quanto está o dólar?".

A regra escolhe um só, e o outro sumia sem uma palavra: quem perguntou duas coisas não tinha como
saber se a segunda foi lida. Aqui a frase é cortada nas emendas e cada pedaço é lido sozinho.

O erro caro é achar um segundo assunto onde não há. "Meu limite é baixo, quero aumentar" é um pedido
com o motivo junto. Por isso o pedaço precisa pedir ou perguntar por conta própria, ou ser só o nome
do assunto ("meu limite e o dólar").
"""

import re
from dataclasses import dataclass

from src.nlu import lexicon
from src.nlu.fields import extract_currencies
from src.nlu.rules import classify, is_for_someone_else, is_negated, is_question
from src.nlu.text import clean, compose, fold

# O que dá para reconhecer sozinho em meia frase. "Por que negaram?" fica de fora: em "por que
# negaram? quero aumentar" os dois pedaços falam da mesma coisa.
_SUBJECTS = frozenset(
    {
        "urgent_security",
        "human_handoff",
        "my_data",
        "request_status",
        "unsupported_service",
        "decrease_limit",
        "request_increase",
        "interview",
        "exchange_rate",
        "credit_limit",
        "score_info",
    }
)
# A resposta do primeiro já traz a do segundo: a tela do limite mostra o score, o cartão de um pedido
# mostra o limite de hoje, e a entrevista termina no score.
_ALREADY_ANSWERS = {
    "credit_limit": {"score_info"},
    "request_increase": {"credit_limit", "request_status"},
    "decrease_limit": {"credit_limit"},
    "interview": {"score_info"},
    "request_status": {"request_increase"},
}
# Ponto ou vírgula no meio de um número não separa nada: "US$ 5.000 em reais" virava uma cotação de US$ 5.
_SEAM = re.compile(
    r"(?:[;!?\n]|[.,](?!\d))+|\s(?=(?:e|and|mas|but|tambem|also|depois|then|alem disso|plus)\s)"
)
_JOINER = re.compile(
    r"^(?:(?:e|and|mas|but|tambem|also|depois|then|ai|alem disso|plus|ainda|as well)\s+)+"
)
_ASKS = lexicon.alternatives(
    f"{lexicon.WISH_VERBS}|{lexicon.RAISE_VERBS}|{lexicon.LOWER_VERBS}|{lexicon.CHANGE_VERBS}"
    r"|saber|ver|mostr\w+|consultar|fala|falar|diz|diga|dizer|atualizar|atualiza|fazer|pagar"
    r"|know|see|show|check|tell|update|talk|speak|pay"
)
# "Meu limite", "o dólar", "a cotação do euro": o pedaço é só o nome do que se quer.
_ONLY_A_NAME = re.compile(
    r"(?:(?:o|a|os|as|meu|minha|do|da|de|the|my|of|for|cotacao|valor|preco|taxa|rate|price) )*"
    r"(?:limite?(?: de credito)?|credit limit|score|pontuacao|dolar(?:es)?|dollars?|euros?|libras?"
    r"|pounds?|ienes?|yen)"
    r"(?: (?:rate|hoje|today|agora|now|tambem|too|por favor|please))*"
)


@dataclass(frozen=True)
class Subject:
    intent: str
    # O pedaço da mensagem que fala dele, como o cliente escreveu.
    text: str


def subjects_in(text: str) -> list[Subject]:
    """Os assuntos da mensagem, na ordem em que aparecem, sem os que outro já responde."""
    pieces = _pieces(text)
    if len(pieces) < 2:
        return []
    intents = [_asked_in(piece) for piece in pieces]
    found: dict[str, Subject] = {}
    for index, (piece, intent) in enumerate(zip(pieces, intents, strict=True)):
        if intent is None:
            continue
        if _is_only_a_name(piece):
            # "Meu limite e baixo", sem acento, corta no lugar errado e deixa o nome sozinho. Ele só
            # conta quando o pedaço do lado também é um assunto.
            beside = intents[index + 1] if index + 1 < len(pieces) else intents[index - 1]
            if beside is None:
                continue
        found.setdefault(intent, Subject(intent, piece))
    covered = {name for intent in found for name in _ALREADY_ANSWERS.get(intent, ())}
    return [subject for subject in found.values() if subject.intent not in covered]


def _pieces(text: str) -> list[str]:
    original, folded = compose(text), fold(text)
    pieces, start = [], 0
    for seam in (*_SEAM.finditer(folded), None):
        if seam and original[seam.end() : seam.end() + 1] in ("é", "É"):
            # "Meu limite é baixo": dobrado, o verbo fica igual à emenda.
            continue
        end = seam.end() if seam else len(folded)
        piece = original[start:end].strip()
        if joiner := _JOINER.match(fold(piece)):
            piece = piece[joiner.end() :]
        if piece:
            pieces.append(piece)
        start = end
    return pieces


def _is_only_a_name(piece: str) -> bool:
    return _ONLY_A_NAME.fullmatch(clean(piece)) is not None


def _asked_in(piece: str) -> str | None:
    if is_negated(piece) or is_for_someone_else(piece):
        return None
    intent = classify(piece).intent
    if intent not in _SUBJECTS:
        return None
    if intent == "exchange_rate" and not extract_currencies(piece).codes:
        # Sem a moeda, a resposta seria outra pergunta por cima da primeira.
        return None
    # Quem conta um roubo não pede nada, e é o que mais precisa de resposta.
    asks = (
        intent == "urgent_security"
        or is_question(piece)
        or _ASKS.search(clean(piece)) is not None
        or _is_only_a_name(piece)
    )
    return intent if asks else None
