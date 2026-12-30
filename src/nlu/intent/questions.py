"""Pergunta, pedido educado ou comentário.

"Pode aumentar meu limite?" tem a forma de uma pergunta e pede uma ação; "tenho 12 mil de limite?"
pergunta mesmo. Só a segunda cala as pistas de mudança.
"""

import re

from src.nlu import lexicon
from src.nlu.intent.vocabulary import ANY_RAISE, LOWER
from src.nlu.text import clean, fold

# "why do you not raise my limit?" sugere, não recusa.
WHY_NOT = re.compile(r"(?<!\w)(?:why|por que|porque)(?: \w+){0,3} (?:nao|not)(?!\w)")

_QUESTION_WORD = re.compile(
    r"(?:(?:e|mas|and|but|so|entao|ai|oi|ola|hi|hey|hello|ah|voce|ok) )*"
    r"(?:qual|quais|quanto|quanta|quantos|quantas|quando|onde|quem|como|por que|pq|o que|que horas"
    r"|cade|sera que|compensa|vale a pena|adianta"
    # "Devo 5 mil ao banco" conta uma dívida; "devo aumentar" pergunta.
    rf"|(?:eu )?(?:devo|deveria) (?:{ANY_RAISE}|{LOWER})"
    r"|(?:does|do|did|will|would|can|could|is) (?:raising|increasing|lowering|reducing|getting|asking)"
    r"|what|which|how|when|where|who|why|whose"
    r"|(?:is|are|was|were|am|do|does|did|has|have|had|will|would|could|should|can|may)"
    r" (?:i|you|he|she|it|we|they|my|the|this|that|there|your)"
    # "Does everyone get 5000?" pergunta dos outros. "Can anyone raise my limit?" pede.
    r"|(?:is|are|do|does|did|has|have)(?: (?:most|many|other|all|some|your|any))?"
    r" (?:people|customers|clients|users|others|folks|most|everyone|everybody|anyone|anybody))(?!\w)"
)

_INDIRECT_QUESTION = lexicon.alternatives(
    r"(?:quero|queria|gostaria de|preciso) (?:saber|entender)|me (?:diz|diga|fala|explica)"
    r"|(?:want|like|need) to (?:know|understand)|tell me|i wonder|wondering"
)

# "Pode aumentar meu limite?" e "can I get a higher limit?" pedem uma ação com educação.
_POLITE_REQUEST = re.compile(
    r"(?<!\w)(?:"
    r"(?:voce |voces )?(?:pode|podem|poderia|poderiam|consegue|conseguem|da para|daria para|tem como"
    r"|teria como|sera que da para|posso|como (?:faco|eu faco|fazer) para|que tal|como"
    r"|(?:e|seria) possivel|(?:tem|teria|existe) (?:jeito|forma|possibilidade) de)"
    rf" (?:\w+ ){{0,2}}?(?:{ANY_RAISE}|{LOWER}|{lexicon.CHANGE_VERBS}|ter|pedir|solicitar|ser|atualizar|fazer|ver|melhorar)"
    # "I was wondering if you could...": o rodeio é educação, e o pedido vem logo depois.
    r"|(?:(?:can|could|would|will|may) (?:not )?(?:you|i|we|anyone|anybody|someone|somebody)|if (?:you|i|we) (?:can|could|would)"
    r"|(?:is|would) it (?:be )?possible to|is there (?:a|any) way to)"
    r" (?:(?:please|kindly|possibly|like|maybe|just) )?"
    rf"(?:{ANY_RAISE}|{LOWER}|{lexicon.CHANGE_VERBS}|up|have|request|ask|apply|update|improve|show|check|give|do something|help)"
    r"|how (?:do|can|could|would) i (?:\w+ ){0,1}?"
    rf"(?:{ANY_RAISE}|{LOWER}|{lexicon.CHANGE_VERBS}|request|ask|apply|update|improve)"
    r"|how about|what about"
    r")(?!\w)"
)

_ASKS_WHAT_FOR = re.compile(r"(?:para que|what for)$")
_ASKS_WHY = re.compile(r"(?:(?:e|mas|and|but|so|entao) )?(?:por que|porque|pq|why)(?!\w)")


def is_question_clause(clause: str, *, marked: bool) -> bool:
    # "Why would I raise my limit?" tem a forma do pedido educado e duvida dele.
    if _ASKS_WHY.match(clause) and not WHY_NOT.search(clause):
        return True
    if _POLITE_REQUEST.search(clause):
        return False
    if _QUESTION_WORD.match(clause) or _INDIRECT_QUESTION.search(clause):
        return True
    if _ASKS_WHAT_FOR.search(clause):
        return True
    # "e 1000?" é uma contraproposta; "tenho 12 mil de limite?" é uma pergunta.
    words = [word for word in clause.split() if not word.isdigit() and word not in ("mil", "k", "e", "and")]
    return marked and len(words) > 2


def is_question(text: str) -> bool:
    """Pede informação. Pedido educado ("pode aumentar meu limite?") não é pergunta."""
    folded = fold(text)
    pieces = re.split(r"(?<=[?!;\n])|,(?!\d)|\.(?!\d)", folded)
    return any(
        is_question_clause(cleaned, marked=piece.rstrip().endswith("?"))
        for piece in pieces
        if (cleaned := clean(piece))
    )


# Em quatro palavras ninguém comenta de passagem: "dólar hoje" pergunta.
SHORT_MESSAGE = 4

# Mais estreita que `WISH`, que tem "get" e "go": eles cabem em qualquer comentário.
ASKS_FOR = lexicon.alternatives(
    r"quero|queria|preciso|gostaria|desejo|solicito|por favor|me (?:da|de|diz|diga|fala|fale|passa|mostra|manda|informa|ajuda|ve)"
    r"|tem como|da para|pode|podem|poderia|consigo|quanto|qual|como (?:faco|eu faco|fazer)|ver|saber|consultar"
    r"|want|need|would like|like to|please|(?:give|show|tell|send|get|help) me|can|could|how (?:much|do|can|to)|what is|check|let me"
)

# "Paguei o boleto ontem", "I got paid": já aconteceu, e ninguém pediu nada.
ALREADY_DONE = re.compile(
    r"(?:(?:eu|i|ja|ontem|hoje|we|a gente) )*(?:paguei|fiz|recebi|mandei|gastei|usei|comprei|saquei|transferi|paid|got|made|sent|received|spent|used|bought)(?!\w)"
)


def wants_something(text: str, whole: str) -> bool:
    """Pergunta, pede ou é curta. Fora disso o assunto apareceu de passagem: "o aumento da
    gasolina está um absurdo"."""
    if is_question(text):
        return True
    if ALREADY_DONE.match(whole):
        return False
    if len(whole.split()) <= SHORT_MESSAGE:
        return True
    return ASKS_FOR.search(whole) is not None or _POLITE_REQUEST.search(whole) is not None
