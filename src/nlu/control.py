"""As respostas que funcionam em qualquer ponto da conversa, nos dois idiomas.

Um cliente em inglês não conseguia cancelar, sair nem dizer não dentro de um fluxo, e
"that's wrong" gravava um perfil errado porque o "s" da contração contava como "sim". As
regras aqui são estreitas de propósito:

- compara a mensagem inteira ou a primeira oração, nunca uma palavra solta no meio;
- um "sim" seguido de ressalva, número ou recusa não é um sim. Quem recebe `None` pergunta
  de novo, que é o custo certo quando a alternativa é gravar algo que ninguém pediu.
"""

import re
from typing import Literal

from src.nlu import lexicon
from src.nlu.text import clauses, clean

Control = Literal["cancel", "yes", "no", "goodbye", "human", "repeat"]


def _whole(*patterns: str) -> re.Pattern[str]:
    return re.compile("|".join(patterns))


# "sim quero", "claro pode ser", "yes go ahead": respostas em sequência, sem vírgula.
_YES_UNIT = f"(?:{lexicon.YES_PT}|{lexicon.YES_EN})"
# "pode ser no cartão?" aceita e diz onde; o "no" aqui é a preposição portuguesa.
_YES_WHERE = r"(?:sim|pode ser|yes) (?:no|na|nos|nas|em|on|in)(?: \w+){1,3}"
_YES = re.compile(rf"{_YES_UNIT}(?: {_YES_UNIT})*|{_YES_WHERE}")
_ACCEPTS_WITH_A_QUESTION = re.compile(_YES_WHERE)
# "simm", "yess", "naoo": ênfase com uma letra a mais, só como mensagem inteira. Com três ou mais
# letras quem resolve é `text.clean`.
_DOUBLED_END = re.compile(r"([^\W\d_])\1$")
_NO = _whole(rf"(?:nao |no |nah |nope )*(?:{lexicon.NO_PT}|{lexicon.NO_EN})(?: nao)?")
# "Please cancel", "can you cancel it": a cortesia na frente deixava o cartão de pé.
_ASKING_NICELY = (
    r"(?:(?:please|kindly|just|actually|sorry|can (?:you|we)|could (?:you|we)|i would like to"
    r"|por favor|por gentileza|voce pode|da para) )*"
)
_CANCEL = _whole(rf"{_ASKING_NICELY}(?:{lexicon.CANCEL_PT}|{lexicon.CANCEL_EN})")
_GOODBYE = _whole(lexicon.GOODBYE_PT, lexicon.GOODBYE_EN)
_REPEAT = _whole(lexicon.REPEAT_PT, lexicon.REPEAT_EN)
_HUMAN_WHOLE = _whole(lexicon.HUMAN_WHOLE)
_HUMAN = lexicon.alternatives(f"{lexicon.HUMAN_REQUEST_PT}|{lexicon.HUMAN_REQUEST_EN}")
_TIRED = lexicon.alternatives(lexicon.TIRED_OF_THE_MACHINE)
_STAFF = lexicon.alternatives(lexicon.STAFF)
_ASKS_FOR_STAFF = lexicon.alternatives(lexicon.ASKS_FOR_STAFF)
_CALL_ME = lexicon.alternatives(lexicon.CALL_ME)
_MY_JOB = lexicon.alternatives(lexicon.HUMAN_IS_MY_JOB)
_SOFT_NEGATION = lexicon.alternatives(r"nao quero|nao preciso|do not want|do not need")

# "Sim, eu confirmo", "yes, send it": o sujeito e o objeto não mudam o que foi aceito.
_PLAIN_YES = re.compile(
    rf"{_YES_UNIT}(?: {_YES_UNIT})*|eu (?:confirmo|quero|aceito|autorizo|concordo)"
    r"|(?:quero|confirmo) isso|(?:pode )?(?:faz|fazer|faca) isso|vai|vai la|agora(?: mesmo)?"
    r"|i (?:want|confirm|accept|approve) (?:it|this|that)|send it|now|right now"
    r"|(?:it is )?all good|everything (?:is|looks) (?:right|correct|good|fine)"
)
# "I think so" ainda está pensando.
_HEDGE = re.compile(r"acho que sim|i think so")

# "Voltar" abandona o que está em curso, a não ser onde existe uma pergunta anterior.
_GO_BACK = _whole(
    r"(?:quero |pode |posso |vamos )?voltar?"
    r"(?: (?:atras|um passo|uma (?:etapa|pergunta)|(?:para )?a (?:pergunta |etapa )?anterior))?"
    r"|errei(?: aqui| essa| esta)?|digitei errado|me enganei",
    r"(?:(?:i want to|can i|let me|can we) )?go back(?: (?:one|a) (?:step|question))?|back"
    r"|previous (?:question|step)|i made a (?:mistake|typo)|i (?:got|typed) (?:it|that) wrong",
)

# "Sorry" sozinho pede para repetir. Com algo depois, é só educação antes da resposta.
_APOLOGY = re.compile(
    r"(?:me )?desculp[ae]|foi mal|perdao|(?:i am )?(?:so )?sorry|excuse me|pardon(?: me)?"
)

_COURTESY = _whole(
    lexicon.THANKS_PT, lexicon.THANKS_EN, lexicon.GREETING_PT, lexicon.GREETING_EN,
    rf"(?:{lexicon.LEADING_FILLERS})", r"please|kindly|sorry|por favor|por gentileza",
)  # fmt: skip
_THANKED = re.compile(rf"(?<!\w)(?:{lexicon.THANKS_PT}|{lexicon.THANKS_EN})$")
_LEAD = re.compile(rf"^(?:(?:{lexicon.LEADING_FILLERS}) )+(?=\w)")
_TRAIL = re.compile(rf"(?: (?:{lexicon.TRAILING_FILLERS}))+$")

# Só como mensagem inteira: uma letra no meio de uma frase não é resposta.
_SINGLE_LETTERS: dict[str, Control] = {"s": "yes", "ss": "yes", "y": "yes", "n": "no", "nn": "no"}
_THUMBS: dict[str, Control] = {"👍": "yes", "👌": "yes", "✅": "yes", "👎": "no", "❌": "no"}


def _forms(clause: str) -> tuple[str, ...]:
    """A oração como veio e sem os enfeites ("ah, então cancela por favor")."""
    trimmed = _TRAIL.sub("", clause)
    return clause, trimmed, _LEAD.sub("", clause), _LEAD.sub("", trimmed)


def _match_clause(clause: str) -> Control | None:
    forms = _forms(clause)
    patterns: tuple[tuple[Control, re.Pattern[str]], ...] = (
        ("cancel", _CANCEL),
        ("goodbye", _GOODBYE),
        ("human", _HUMAN_WHOLE),
        ("no", _NO),
        ("yes", _YES),
        ("repeat", _REPEAT),
    )
    for name, pattern in patterns:
        if any(pattern.fullmatch(form) for form in forms):
            return name
    if _TIRED.search(clause):
        return "human"
    if _SOFT_NEGATION.search(clause) or _MY_JOB.search(clause):
        return None
    if _HUMAN.search(clause) or _CALL_ME.search(clause):
        return "human"
    if _STAFF.search(clause) and _ASKS_FOR_STAFF.search(clause):
        return "human"
    return None


def _emoji(text: str) -> Control | None:
    symbols = {char for char in text if not char.isspace() and char not in "\ufe0f🏻🏼🏽🏾🏿"}
    answers = {_THUMBS.get(symbol) for symbol in symbols}
    return answers.pop() if len(answers) == 1 else None


_CONDITIONS_A_YES = lexicon.alternatives(lexicon.CONDITIONS_A_YES)
_NOT_LEAVING_YET = lexicon.alternatives(lexicon.NOT_LEAVING_YET)


def _qualifies(rest: list[str]) -> bool:
    """O que vem depois do "sim" muda o que foi aceito ("sim, mas a renda é 7 mil")."""
    return any(
        clause.split()[0] in lexicon.CONTRAST_WORDS
        or clause.startswith("so que ")
        or _CONDITIONS_A_YES.match(clause)
        or any(char.isdigit() for char in clause)
        for clause in rest
    )


_GOES_AHEAD = lexicon.alternatives(lexicon.GOES_AHEAD)


def _changes_the_subject(rest: list[str]) -> bool:
    """ "Perfeito, mais um robô inútil" e "great, now my card is blocked" não aceitam nada.

    Só vale para a concordância frouxa, que também serve de ironia: gravar por engano custa mais
    que perguntar de novo. "Sim, no meu cartão" já respondeu.
    """
    return any(
        _match_clause(clause) is None
        and not _COURTESY.fullmatch(clause)
        and not _GOES_AHEAD.search(clause)
        for clause in rest
    )


def _takes_it_back(clause: str) -> bool:
    """O "não" foi reflexo: "não, está certo", "no, that's right". "Não, por favor" recusa."""
    polite = clause in lexicon.SOFT_YES or clause in ("por favor", "please")
    return _match_clause(clause) == "yes" and not polite


def is_plain_yes(text: str, *, repeating: re.Pattern[str] | None = None) -> bool:
    """O "sim" e mais nada: cada oração confirma ou é cortesia.

    `control` lê "sim, espera" e "yes, on one condition" como sim, e para abrir um fluxo basta. Para
    gravar não: o que vem depois muda o que foi aceito, e uma lista de ressalvas nunca fica pronta.
    Esta é a lista do que pode acompanhar o sim. `repeating` acrescenta o que o cliente pode repetir
    da própria pergunta ("sim, pode aumentar").
    """
    if control(text) != "yes":
        return False
    if len(clean(text).split()) <= 1:
        return True
    return all(
        _COURTESY.fullmatch(clause)
        or any(
            (_PLAIN_YES.fullmatch(form) and not _HEDGE.fullmatch(form))
            or (repeating is not None and repeating.fullmatch(form))
            for form in _forms(clause)
        )
        for clause in clauses(text)
    )


def goes_back(text: str) -> bool:
    """ "voltar", "errei", "go back": quer a pergunta anterior. "Voltar ao menu" não quer."""
    parts = clauses(text)
    return bool(parts) and any(_GO_BACK.fullmatch(form) for form in _forms(parts[0]))


def is_polite_no(text: str) -> bool:
    """ "Não, obrigado": recusa e já se despede, então oferecer o menu seria insistir."""
    return control(text) == "no" and _THANKED.search(clean(text)) is not None


def is_soft_yes(text: str) -> bool:
    """ "ok", "beleza", "great": concorda, mas também só acusa recebimento.

    "Ok obrigado", sem a vírgula, é a mesma cortesia. Lida como um "sim" claro, ela confirmava um
    aumento de limite.
    """
    parts = clauses(text)
    return bool(parts) and any(form in lexicon.SOFT_YES for form in _forms(parts[0]))


def control(text: str) -> Control | None:
    """O comando de conversa que a mensagem é, ou `None` se ela diz outra coisa.

    `cancel` abandona o fluxo; `no` só recusa o que foi perguntado. "Sair" é despedida e
    "exit"/"quit" cancelam: em inglês as duas palavras são ditas a um formulário, não a
    uma pessoa, e cancelar é a leitura que menos custa se estiver errada.
    """
    whole = clean(text)
    if whole in _SINGLE_LETTERS:
        return _SINGLE_LETTERS[whole]
    parts = clauses(text)
    if not parts:
        return _emoji(text)

    if len(parts) > 1 and _APOLOGY.fullmatch(parts[0]):
        parts = parts[1:]

    # "obrigado, tchau" e "ok, cancela": a cortesia da frente não é a resposta.
    while len(parts) > 1 and _COURTESY.fullmatch(parts[0]) and _match_clause(parts[1]):
        parts = parts[1:]

    first, rest = _match_clause(parts[0]), parts[1:]
    if first is None:
        # "sim sim, pode": sem vírgula a frase inteira ainda pode ser uma resposta.
        return _match_clause(whole if len(parts) > 1 else _DOUBLED_END.sub(r"\1", whole))

    later = {_match_clause(clause) for clause in rest}
    if first == "no" and "goodbye" in later:
        return "goodbye"
    if first == "no" and any(_takes_it_back(clause) for clause in rest):
        return None
    if "?" in text and first in ("yes", "goodbye"):
        # "certo?" e "só isso?" perguntam. Contar como resposta gravaria um perfil ou
        # encerraria a conversa. "Pode ser no cartão?" já aceitou e pergunta outra coisa.
        return first if _ACCEPTS_WITH_A_QUESTION.fullmatch(parts[0]) else None
    if first == "goodbye" and any(
        _match_clause(clause) is None
        and not _COURTESY.fullmatch(clause)
        and (_NOT_LEAVING_YET.search(clause) or _CONDITIONS_A_YES.match(clause))
        for clause in rest
    ):
        # Encerrar custa um novo login; perguntar o que falta não custa nada.
        return None
    if first == "yes":
        if parts[0] in lexicon.SOFT_YES:
            for stronger in ("cancel", "goodbye", "no", "human"):
                if stronger in later:
                    return stronger  # type: ignore[return-value]
            if _changes_the_subject(rest):
                return None
        if later & {"cancel", "no", "goodbye"} or _qualifies(rest):
            return None
    return first
