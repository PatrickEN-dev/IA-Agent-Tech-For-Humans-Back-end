"""Um valor junto do limite: é um pedido, e para cima ou para baixo?

"Quero 9 mil de limite" pede sem dizer o verbo, e "deixa em 2 mil" não diz a direção. Errar a direção
é o pior erro daqui, então na dúvida nada é pontuado e a conversa pergunta.
"""

import re

from src.nlu import framing, lexicon
from src.nlu.amounts import find_amounts, scan
from src.nlu.constructions import LIMIT
from src.nlu.control import control
from src.nlu.intent.change_requests import ONLY_TALKS_ABOUT
from src.nlu.intent.evidence import Evidence
from src.nlu.intent.ownership import is_someone_elses
from src.nlu.intent.questions import is_question
from src.nlu.intent.refusals import is_only_a_value, refuses
from src.nlu.intent.vocabulary import (
    ANY_NEGATION,
    CARD,
    LIMIT_WORD,
    PLEASANTRY,
    PROFILE_STATEMENT,
    VALUE,
    WISH,
)
from src.nlu.text import clean, fold

_OWNED_OR_PAST = lexicon.alternatives(
    r"tenho|tinha|era|eram|foi|estava|gastei|usei|paguei|devo|devendo|ganho|recebo|ganhei|caiu"
    # "I make 5k" conta uma renda; "make it 5k" pede.
    r"|sobra|sobrou|i have|i had|had|has|was|were|used to|spent|used|owe|earn|(?:i|we|and|also) make"
)

# "Quero sacar 9 mil do limite": o valor é do saque, não do limite.
SPENDING = lexicon.alternatives(
    r"sacar|gastar|usar|transferir|parcelar|pagar|comprar|financiar"
    r"|withdraw|spend|use|transfer|pay|buy"
)


def asks_for_the_amount(clause: str) -> bool:
    """O valor da oração é o limite que a pessoa quer, e não um comentário sobre ele."""
    found = scan(clause).found
    if not found and not re.search(r"\d", clause):
        return False
    start = found[0].start if found else len(clause)
    if _OWNED_OR_PAST.search(clause) or is_someone_elses(clause, start):
        return False
    if ONLY_TALKS_ABOUT.search(clause) or framing.only_mentions(clause, start):
        return False
    if ANY_NEGATION.search(clause[:start]):
        return False
    if wish := WISH.search(clause):
        # "According to your site I could get 10000": o verbo está lá, e ninguém pediu.
        asked = framing.has_a_lead_in(clause[:start]) or framing.opens_the_order(clause[: wish.start()])
        return asked and not SPENDING.search(clause[:start])
    return LIMIT_WORD.search(clause) is not None and is_only_a_value(clause)


# Pôr em um valor não diz se sobe ou desce. Com mais alguma coisa na frase ("meu filho vai usar o
# cartão") o motivo costuma ser baixar, e errar a direção é o pior erro daqui: a regra se cala.
_ONLY_SETS = lexicon.alternatives(f"{lexicon.CHANGE_VERBS}|mudar")

_ALWAYS_UP = lexicon.alternatives(f"{lexicon.WISH_VERBS}|request|solicito|pedir|give me")

# "Quero só 500" e "900 que tá bom" costumam ser menos do que já se tem.
_ONLY_THAT_MUCH = re.compile(
    rf"(?<!\w)(?:so|somente|apenas|only|just) (?:\w+ ){{0,1}}?(?:r )?(?:{VALUE})|(?:{VALUE})(?: reais)? (?:ja |que |e |is )*(?:esta bom|ta bom|basta|chega|enough|fine|plenty|da e sobra)(?!\w)"
)

_HOLDING_BACK = lexicon.alternatives(
    r"gast\w+ (?:demais|muito|tanto|menos|a toa)|(?:nao|sem|parar de) (?:\w+ ){0,2}gastar|me control\w+|economizar|tentacao|por seguranca|mais segur[oa]"
    r"|overspen\w+|spend(?:ing)? (?:less|too much|so much|so freely)|(?:not|stop)(?: \w+){0,2} (?:spend|spending|overspending)|control (?:my|myself)|tempt\w+|for safety|safer"
    # "Mais ou menos 5 mil" e "pelo menos 5 mil" não baixam nada.
    r"|down|smaller|(?<!or )less|lower|descer|desca|desce|cair|caia|(?<!ou )(?<!pelo )(?<!ao )menos|menor|reduzir|suficiente|(?:is|be) enough|fic(?:ar|o|a|aria) so|so com|just keep|keep it"
    r"|nao preciso de (?:mais|tanto)|do not need (?:more|that much|so much)|no more than|at most|no maximo|nao mais (?:do )?que"
)


def _holds_back(clause: str) -> bool:
    """ "Não gosto de dever" segura. "Não 8 mil" corrige o valor, e "não cobre minhas contas" pede
    mais."""
    if not ANY_NEGATION.search(clause) or scan(clause).found:
        return False
    return LIMIT_WORD.search(clause) is None or refuses(clause)


def _knows_the_direction(parts: list[str], evidence: Evidence) -> bool:
    asking = [clause for clause in parts if asks_for_the_amount(clause)]
    if evidence.scores.get("request_increase", 0) > 1:
        return True
    others = [clause for clause in parts if clause not in asking]
    if any(map(_ONLY_THAT_MUCH.search, parts)) or any(map(_holds_back, others)):
        return False
    if any(_ALWAYS_UP.search(clause) for clause in asking):
        return True
    rest = [c for c in parts if c not in asking and not PLEASANTRY.fullmatch(c) and control(c) is None]
    return not rest or any(_HOLDING_BACK.search(c) for c in parts) or not any(map(_ONLY_SETS.search, asking))


_MORE = lexicon.alternatives(r"mais|more|extra|additional|another")
_ON_THE_CARD = lexicon.alternatives(rf"{CARD}|{LIMIT}|credito|credit")


def _asks_for_more(text: str, parts: list[str]) -> bool:
    """ "Mais 2 mil no cartão", "2k more on my card": o "mais" com valor já dá a direção."""
    return any(
        any(item.amount.kind in ("delta", "percent") and item.amount.value > 0 for item in scan(clause).found)
        and _MORE.search(clause)
        and _ON_THE_CARD.search(clause)
        and not (_OWNED_OR_PAST.search(clause) or ANY_NEGATION.search(clause) or ONLY_TALKS_ABOUT.search(clause))
        and not framing.only_mentions(clause)
        and not (_HOLDING_BACK.search(clause) or is_someone_elses(clause, len(clause)))
        for clause in parts
    )


_FROM_TO = re.compile(r"(?<!\w)(?:de|from) .*?(?:para|pra|to) ")

# "My limit is 9k, I want 3k": o que se tem vem antes do que se quer.
_HAS_ONE_WANTS_OTHER = re.compile(
    rf"(?<!\w)(?:{LIMIT}|tenho|have) (?:\w+ ){{0,3}}?(?:\d|\w+ mil)[\w ]*? (?:quero|queria|preciso|want|need|make|deixa|coloca|bota|set|put)(?!\w)"
)

# "Make it 1500 instead of 800": o valor de hoje vem depois.
_INSTEAD_OF = re.compile(r"(?<!\w)(?:instead of|rather than|em vez de|ao inves de|no lugar de)(?!\w)")


def _resolve_direction(text: str, evidence: Evidence) -> None:
    """ "de 12 mil para 8 mil" cita os dois valores: dá para saber que é uma redução."""
    values = [amount.value for amount in find_amounts(text) if amount.kind == "absolute"]
    folded = fold(text)
    if _INSTEAD_OF.search(folded):
        values.reverse()
    elif not (_FROM_TO.search(folded) or _HAS_ONE_WANTS_OTHER.search(clean(text))):
        return
    if len(values) == 2 and values[1] < values[0]:
        terms = evidence.terms.pop("request_increase", [])
        evidence.scores.pop("request_increase", None)
        evidence.add("decrease_limit", 3, terms)


_WANTS_A_VALUE = re.compile(
    rf"(?:eu |i )?(?:so )?(?:quero|queria|preciso de|want|need) (?:uns |pelo menos |at least )?(?:{VALUE})(?: reais)?"
)


def score_amounts(text: str, parts: list[str], evidence: Evidence) -> None:
    """Um valor junto do limite é um pedido, a menos que a frase pergunte ou conte algo."""
    whole = clean(text)
    amounts = find_amounts(text)
    unclear = scan(text).unclear
    if not (amounts or unclear) or evidence.refused:
        return
    if is_question(text):
        # "Isso é limite de gente? quero 3 mil": a pergunta é de outra oração, e esta só pede.
        if LIMIT_WORD.search(whole) and any(_WANTS_A_VALUE.fullmatch(part) for part in parts):
            evidence.add("request_increase", 3, [amounts[0].text if amounts else "valor"])
        return

    if _asks_for_more(text, parts):
        evidence.add("request_increase", 3, [amounts[0].text])
    if LIMIT_WORD.search(whole):
        if any(asks_for_the_amount(clause) for clause in parts) and _knows_the_direction(parts, evidence):
            # "Deixa em 2 mil" não diz se sobe ou desce; "pra eu não gastar tanto" diz.
            terms = [amounts[0].text if amounts else "valor"]
            if "request_increase" in evidence.scores or not (down := _HOLDING_BACK.search(whole)):
                evidence.add("request_increase", 3, terms)
            else:
                evidence.add("decrease_limit", 3, [*terms, down.group()])
        _resolve_direction(text, evidence)

    if PROFILE_STATEMENT.search(whole) and "request_increase" not in evidence.scores:
        evidence.add("interview", 2, PROFILE_STATEMENT.findall(whole)[:1])
