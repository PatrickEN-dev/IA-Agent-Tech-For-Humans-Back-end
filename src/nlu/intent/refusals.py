"""O que o cliente disse que NÃO quer.

Nem todo "não" recusa: "não consigo aumentar?" pede, e "12 mil não, 10 mil" corrige o valor. Por isso
a recusa é lida na oração em que está, e outra oração que peça a desfaz.
"""

import re

from src.nlu import framing, lexicon
from src.nlu.amounts import find_amounts, scan
from src.nlu.control import control
from src.nlu.intent.cues_en import CUES_EN
from src.nlu.intent.cues_pt import CUES_PT
from src.nlu.intent.questions import WHY_NOT
from src.nlu.intent.vocabulary import ANY_RAISE, LOWER, THANKS, WISH
from src.nlu.text import clauses

# Quem recusa. "Não consigo", "não dá pra aumentar?" e "não sei meu limite" ficam de fora:
# têm um "não" e são pedidos.
_REFUSAL = re.compile(
    r"(?<!\w)(?:"
    r"(?<!quem )(?:nao|nem|nunca|jamais) (?:\w+ ){0,1}?(?:quero|queria|preciso|precisa(?! ser)|desejo|gostaria"
    rf"|pretendo|vou querer|vou (?:{ANY_RAISE}|{LOWER}|atualizar|mudar|alterar|refazer|pedir|fazer)|e para|era para|mexe|mexa|muda|mude|altera|altere)"
    rf"|(?:nao|nem|nunca|jamais) (?:(?:me|o|a|meu|mais) ){{0,2}}(?:{ANY_RAISE}|{LOWER})"
    r"|(?:do not|not|never|does not|will not|would not) (?:\w+ ){0,1}?"
    r"(?:want|wanna|need|wish|like|interested|plan|going|touch|change)"
    rf"|(?:do not|not|never) (?:{ANY_RAISE}|{LOWER})"
    # "Don't you lower it" proíbe; "can't you raise it?" pede.
    rf"|(?:do not|never) (?:(?:you|ever|dare|even) ){{1,3}}(?:{ANY_RAISE}|{LOWER})"
    rf"|(?:under no circumstances|(?:em|sob) (?:hipotese|circunstancia) (?:alguma|nenhuma)|would hate to)"
    rf"(?: \w+){{0,2}}? (?:{ANY_RAISE}|{LOWER})"
    rf"|(?:changed my mind (?:about|on)|mudei de ideia (?:sobre|quanto a)|desisti d[eo])(?: \w+){{0,2}}?"
    rf" (?:{ANY_RAISE}|{LOWER}|aumento|increase)"
    r"|no need for (?:\w+ ){0,2}?(?:limit|increase|raise|credit)"
    # Recusas sem "não": "parem de aumentar", "stop raising", "no need to raise".
    r"|de jeito nenhum|de forma alguma|no way|ultima coisa que (?:eu )?(?:quero|preciso)|last thing (?:that )?i (?:want|need)"
    r"|(?:nem (?:pense|pensem|pensar|venha|venham)(?: em)?|nada de|sem|evit(?:a|e|em|ar)"
    rf"|(?:para|pare|parem|parar) de) (?:\w+ ){{0,1}}?(?:{ANY_RAISE}|{LOWER})"
    rf"|(?:stop|quit|avoid|without|refuse to|no need to|no reason to|rather not) (?:\w+ ){{0,2}}?(?:{ANY_RAISE}|{LOWER})"
    # "12 mil não": em português a negação também fecha a frase.
    r"|(?:\d|mil|k|milhao|milhoes|reais) nao$"
    # "quero o aumento, não a entrevista"
    r"|^(?:e |and |but |mas )?(?:nao|not) (?:a|o|as|os|um|uma|the|an|essa|esse)"
    r"|(?:no more|chega de) (?:\w+ )?(?:increases?|aumentos?)"
    # "leave my limit alone", "deixa meu limite em paz"
    r"|(?:leave|keep) (?:\w+ ){1,3}?(?:alone|as is|as it is|unchanged)"
    r"|(?:deixa|deixe|deixem) (?:\w+ ){1,3}?(?:em paz|quiet[oa]|do jeito que esta)"
    r"|not (?:after|looking (?:for|to)|asking (?:for|to|you to)|trying to)|nao estou (?:pedindo|atras de|procurando)"
    r")(?!\w)"
)


def refuses(clause: str) -> bool:
    return _REFUSAL.search(clause) is not None and WHY_NOT.search(clause) is None


_NOT_FOR_NOW = re.compile(
    r"not (?:today|now|yet|anymore|any more|right now|this (?:time|month|year))|i can not afford (?:it|that)|no way"
    r"|forget it|never mind|deixa para la|esquece|nem pensar|deus me livre"
)


def takes_it_back(parts: list[str]) -> bool:
    """A última oração desiste do que as outras pediram ("raise it to 9k, but not today").

    Só a última: em "9 mil não, 10 mil" e "no, raise it" a recusa veio antes do pedido.
    """
    said = [clause for clause in parts if not THANKS.fullmatch(clause)]
    if len(said) < 2:
        return False
    last = re.sub(r"^(?:mas|but|so que|and|e) ", "", said[-1])
    if last == "desisti" and any(framing.only_mentions(clause) for clause in said[:-1]):
        # "Eu ia baixar o limite, mas desisti" conta a história toda: não há pedido para recusar.
        return False
    return control(last) in ("no", "cancel") or _NOT_FOR_NOW.fullmatch(last) is not None


# "Limite 9000", "9 mil de limite por favor": sem verbo, mas é só o limite e o valor.
# Com qualquer outra palavra ("9 mil de limite é muito") a frase comenta, não pede.
_AROUND_A_BARE_LIMIT = frozenset(
    """
    limite limites limit limits credito credit de do da of a o um uma an the meu my para to ate at
    em por favor please r rs brl reais real novo new ai entao so just uns about
    """.split()
)


def is_only_a_value(clause: str) -> bool:
    """ "9 mil de limite por favor", "limite 9000", "10 mil": o valor e mais nada."""
    found = scan(clause).found
    around = clause[: found[0].start] + clause[found[-1].end :] if found else clause
    has_value = bool(found) or any(char.isdigit() for char in clause)
    known = _AROUND_A_BARE_LIMIT | lexicon.MULTIPLIERS.keys()
    return has_value and all(word in known or word.isdigit() for word in around.split())


# As que pedem uma ação sozinhas, sem depender de uma palavra solta.
_ACTION_CUES = [
    cue
    for cue in (*CUES_PT, *CUES_EN)
    if cue.weight >= 2 and cue.intent in ("request_increase", "decrease_limit", "interview")
]


def _action_in(clause: str) -> bool:
    return any(cue.pattern.search(clause) for cue in _ACTION_CUES)


def is_negated(text: str) -> bool:
    """A mensagem recusa a ação que cita, e nenhuma outra oração a pede.

    "não quero 10 mil, quero 12 mil" não está negada: a segunda oração é um pedido. "12 mil
    não, 10 mil" também não.
    """
    parts = clauses(text)
    if takes_it_back(parts):
        return True
    refused = False
    for clause in parts:
        if refuses(clause):
            refused = True
        elif is_only_a_value(clause):
            return False
        elif WISH.search(clause) and (find_amounts(clause) or _action_in(clause)):
            return False
    return refused
