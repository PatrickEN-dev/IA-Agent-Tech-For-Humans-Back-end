"""O que sobra quando a mensagem não tem assunto de banco: oi, obrigado, tchau, sim e não.

Só é lido depois que `scoring` não achou nada. Cumprimento e agradecimento escondem pedidos ("oi, quanto
eu tenho?", "obrigado, mas não resolveu"), e nesses casos a resposta é abster-se.
"""

import re

from src.nlu import framing, lexicon
from src.nlu.control import control, is_plain_yes, is_soft_yes
from src.nlu.intent.evidence import RuleMatch
from src.nlu.intent.off_topic import off_topic_words
from src.nlu.intent.questions import ASKS_FOR
from src.nlu.intent.refusals import is_negated, refuses
from src.nlu.intent.vocabulary import ANY_NEGATION, PLEASANTRY, SMALL_TALK_LENGTH, THANKS, WISH

# "Obrigadaa": ênfase com uma letra a mais. Com três ou mais, quem resolve é `clean`.
_DOUBLED_END = re.compile(r"([^\W\d_])\1$")

# "Obrigada pela ajuda com o limite": o assunto está dentro do agradecimento.
_THANKS_AT_LENGTH = re.compile(
    rf"(?:(?:{lexicon.LEADING_FILLERS}|muito|many|finally|finalmente|nossa|wow|ah|e|and|mas|but|then|so much|yes|sim|eu|i|we|a gente|really|do|so) )*?"
    r"(?:obrigad[oa]|obrigadao|brigad[oa]|brigadao|brigadinh[oa]|valeu|agradec\w+|grat[oa]|gratidao|thanks|thank you|ty|cheers|appreciate|appreciated)(?!\w)(?: \w+){0,12}"
)

_NOT_JUST_THANKS = lexicon.alternatives(
    r"mas|but|nada|nothing|quero|queria|preciso|gostaria|want|need|can|could|pode|podem|poderia|would|if|se|nao|not|no|never|nunca|when|quando|you (?:to|can)"
)


def is_thanks(clause: str) -> bool:
    if THANKS.fullmatch(clause) or THANKS.fullmatch(_DOUBLED_END.sub(r"\1", clause)):
        return True
    return _THANKS_AT_LENGTH.fullmatch(clause) is not None and not _NOT_JUST_THANKS.search(clause)


_GOES_AHEAD = lexicon.alternatives(lexicon.GOES_AHEAD)

# "Tenho sim, no cartão": diz onde, e continua sendo sim.
_SAYS_WHERE = re.compile(
    r"(?:(?:so|apenas|just|only) )?(?:no|na|nos|nas|em|on|in|com|with)(?! (?:teoria|theory|principio|principle|partes?|part)(?!\w))(?: \w+){1,4}"
)


def _is_only_a_yes(parts: list[str]) -> bool:
    """ "Sim claro, e eu sou o papa" zomba, e "exato, esse é o problema" reclama. `confirm` pode
    gravar, então só vale quando o que acompanha o "sim" também aceita."""
    return all(
        control(clause) == "yes"
        or is_thanks(clause)
        or PLEASANTRY.fullmatch(clause)
        or re.fullmatch(lexicon.LEADING_FILLERS, clause)
        or (_SAYS_WHERE.fullmatch(clause) and not framing.mocks(clause))
        or (_GOES_AHEAD.search(clause) and not framing.only_mentions(clause) and not ANY_NEGATION.search(clause))
        for clause in parts
    )


_GREETING = re.compile(f"{lexicon.GREETING_PT}|{lexicon.GREETING_EN}")

# "Bye" e "tchau" no fim de uma frase curta despedem do mesmo jeito.
_ENDS_WITH_BYE = re.compile(
    r"(?:\w+ ){0,8}(?:bye|bye bye|goodbye|good bye|tchau|xau|adeus|ate logo|ate mais|see you|see ya|see you (?:later|soon|tomorrow|around))(?: (?!(?:nao|not|money|dinheiro|cash)(?!\w))\w+){0,3}"
)

_NOT_LEAVING_YET = lexicon.alternatives(lexicon.NOT_LEAVING_YET)
_CONDITIONS_A_YES = lexicon.alternatives(lexicon.CONDITIONS_A_YES)


def _says_goodbye(text: str, parts: list[str]) -> str | None:
    """Uma oração despede e nenhuma outra pergunta ou pede. Encerrar no meio de um assunto custa
    um novo login, então qualquer dúvida desfaz."""
    if "?" in text:
        return None
    goodbye = next((c for c in parts if control(c) == "goodbye" or _ENDS_WITH_BYE.fullmatch(c)), None)
    others = [clause for clause in parts if clause != goodbye]
    if goodbye is None or _NOT_JUST_THANKS.search(goodbye):
        return None
    if any(
        _NOT_LEAVING_YET.search(clause) or _CONDITIONS_A_YES.match(clause)
        for clause in others
        if control(clause) is None and not is_thanks(clause)
    ):
        return None
    calm = all(
        is_thanks(c) or _GREETING.fullmatch(c) or control(c) in ("goodbye", "yes", "no")
        or (len(c.split()) <= SMALL_TALK_LENGTH and not (ASKS_FOR.search(c) or WISH.search(c)))
        for c in others
    )
    return goodbye if calm else None


# Quem quer consultar ou mudar algo diz isso com um destes, ou manda uma mensagem curta.
_LOOKS_UP = lexicon.alternatives(
    r"ver|vejo|olhar|consultar|consulta|saber|mostrar|mostra|mostre|checar|verificar|conferir"
    r"|diz|diga|fala|falar|informa|informar|lembra|sobre|quanto|qual"
    r"|see|show|check|view|know|tell|remind|look|about|how much|what"
)

_ASKS_HOW_YOU_ARE = lexicon.alternatives(
    r"tudo (?:bem|bom|certo|joia|tranquilo)|como (?:vai|vao|esta|estao)|how (?:are|is|have) (?:you|things|it|your|everyone)|alright|all right"
)


def _only_small_talk(text: str, rest: list[str]) -> bool:
    """O que vem com o "oi" não pergunta nem pede ("que calor!", "nice to meet you")."""
    other = [clause for clause in rest if not PLEASANTRY.fullmatch(clause)]
    if "?" in text and not all(map(_ASKS_HOW_YOU_ARE.search, other)):
        return False
    return all(
        len(clause.split()) <= SMALL_TALK_LENGTH and not (WISH.search(clause) or _LOOKS_UP.search(clause))
        for clause in other
    )


CONTROL_INTENT = {"yes": "confirm", "no": "reject", "cancel": "reject", "goodbye": "goodbye"}

# Pede algo, mas não responde a uma oferta: "PODE repetir?" e "QUERO falar com alguém".
_NOT_AN_ANSWER = lexicon.alternatives(
    r"nao entendi|nao compreendi|como assim|repetir|repete|explicar|explica|esclarecer|reformular"
    r"|falar de novo|dizer de novo|falar com|me atender|repeat|rephrase|explain|not understand"
)

_GREETING_FIRST = re.compile(rf"(?:{lexicon.GREETING_PT}|{lexicon.GREETING_EN})(?!\w)")

# "Não quero outro pedido, só saber daquele": a recusa abre a frase, e o que se quer vem depois.
_SAYS_WHAT_INSTEAD = re.compile(
    r"(?:(?:mas|but|e|and) )?(?:so|apenas|somente|just|only|quero|queria|i (?:just |only |would |want|need))(?!\w)"
)

_STRETCHED = re.compile(r"([^\W\d_])\1{2,}")

# "Não é que eu não queira": as duas negações não recusam.
_NOT_THAT = re.compile(r"(?:nao e que|it is not that|not that)(?!\w)")


def read_small_talk(
    text: str, parts: list[str], whole: str, command: str | None
) -> RuleMatch:
    # "Boa noiteee", "heyyy": a letra repetida é ênfase, não outra palavra.
    parts = [_STRETCHED.sub(r"\1", clause) for clause in parts]
    whole = _STRETCHED.sub(r"\1", whole)

    def found(intent: str, term: str) -> RuleMatch:
        return RuleMatch(intent, (term,), {intent: 2})

    if _NOT_AN_ANSWER.search(whole):
        return RuleMatch(None)
    # "ok, obrigado" fecha um assunto; "sim, obrigado" aceita.
    if command is None and (goodbye := _says_goodbye(text, parts)):
        return found("goodbye", goodbye)
    thanks = next((clause for clause in parts if is_thanks(clause)), None)
    if thanks and any(clause.split()[0] in lexicon.CONTRAST_WORDS for clause in parts):
        # "Obrigado, mas não resolveu": responder "de nada" encerraria uma reclamação.
        return RuleMatch(None)
    if thanks and (command is None or (command == "yes" and is_soft_yes(text))):
        return found("thanks", thanks)
    if command == "yes" and not (_is_only_a_yes(parts) or is_plain_yes(text)):
        return RuleMatch(None)
    if command in CONTROL_INTENT:
        return found(CONTROL_INTENT[command], parts[0] if len(parts) > 1 else whole)
    if _GREETING.fullmatch(parts[0]):
        # "Oi, você consegue me lembrar quanto eu tenho?" cumprimenta e pergunta. O menu que
        # responde ao "oi" esconderia a pergunta.
        # "Tudo certo, menos o valor" não cumprimenta ninguém.
        contrasts = any(clause.split()[0] in lexicon.CONTRAST_WORDS for clause in parts[1:])
        only_greets = not contrasts and _only_small_talk(text, parts[1:])
        return found("greeting", parts[0]) if only_greets else RuleMatch(None)
    if theme := off_topic_words(whole):
        return found("off_topic", theme)
    if refuses(parts[0]) and not _NOT_THAT.match(parts[0]) and is_negated(text) and not any(map(_SAYS_WHAT_INSTEAD.match, parts[1:])):
        return found("reject", parts[0])
    if (greeting := _GREETING_FIRST.match(whole)) and _only_small_talk(text, [whole]):
        return found("greeting", greeting.group())
    return RuleMatch(None)
