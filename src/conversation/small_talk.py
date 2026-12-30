"""Conversa fiada: carinho, curiosidade, uma continha, o medo de errar.

Sem um modelo ligado, "te amo" e "tenho medo de fazer besteira" recebiam "não sei se entendi bem", que é
a pior resposta para quem só queria ser visto. Uma linha basta, e a conversa volta para onde estava.
"""

import re
from decimal import Decimal

from src.i18n import t
from src.nlu.text import clauses, clean, fold
from src.utils.formatting import format_brl

_SO_MUCH = r"(?: (?:muito|demais|tanto|voce|voces|so much|too|guys|all|a lot|robo|bot|robot))*"
_AFFECTION = re.compile(
    rf"(?:eu )?(?:te|vos) (?:amo|adoro){_SO_MUCH}|(?:eu )?(?:amo|adoro) voces?{_SO_MUCH}|(?:voce )?quer (?:casar|namorar|sair) comigo|casa comigo"
    rf"|(?:i )?(?:love|adore) (?:you|u){_SO_MUCH}|(?:will you )?(?:marry me|go out with me)|(?:um )?beijo(?:s)?(?: para voce)?"
    r"|(?:voce |tu )?(?:me ama|gosta de mim)|do you (?:love|like) me"
    r"|(?:voce e|you are) (?:(?:muito|tao|so|very|such a|um|uma|o|a) )*(?:fof[oa]|lind[oa]|cute|adorable|sweet|sweetheart)"
)
_PERSONAL = re.compile(
    r"(?:voce|tu) (?:e|esta) (?:casad[oa]|solteir[oa]|namorando|feliz|cansad[oa]|triste)|quantos anos (?:voce |tu )?tem(?: voce)?|qual (?:e )?(?:a )?(?:sua|tua) idade"
    r"|(?:voce |tu )?(?:tem|tens) (?:um |uma )?(?:namorad[oa]|filh[oa]s?|familia|esposa|marido|mulher|sentimentos|irmaos|time)|onde (?:voce |tu )?(?:mora|vive|nasceu)(?: voce)?|para que time (?:voce )?torce"
    r"|are you (?:married|single|in love|dating anyone|happy|tired|sad)|how old are you|where (?:do you live|were you born|are you from)"
    r"|do you have (?:a |an |any )?(?:girlfriend|boyfriend|wife|husband|kids|children|family|feelings|friends|pets?)"
)
_LEAD = re.compile(r"^(?:(?:e|mas|and|but|so|hey|hi|oi|ola|ei|entao|vem ca|me diz(?: uma coisa)?|tell me) )+")

_SLIP = (
    r"besteiras?|bobagens?|bobagem|burradas?|merda|cagada|algo errado|alguma coisa errada|coisa errada|(?:um |algum )?erro|alguma besteira"
    r"|(?:something|anything|it|the) (?:wrong|stupid|silly|dumb)(?: thing)?|a (?:mistake|mess)"
)
_AFRAID = re.compile(
    r"(?:(?:tenho|estou com|fico com|morro de|to com|da|com) )(?:(?:muito|um pouco de|bastante|tanto) )?(?:medo|receio) de "
    rf"(?:(?:eu )?(?:fazer|falar|dar)(?: \w+)? ?(?:{_SLIP})|(?:eu )?(?:errar|estragar|apertar|clicar|mexer|confirmar)(?: (?!o limite|meu limite)\w+){{0,3}})"
    rf"|(?:e )?se eu (?:errar|estragar|me arrepender|fizer (?:{_SLIP})|(?:apertar|clicar|confirmar)(?: \w+){{0,2}} (?:errado|sem querer))(?: \w+)?"
    rf"|i am (?:(?:so|a bit|really|kind of|very) )?(?:afraid|scared|worried|nervous|terrified)(?: (?:of|about|that|i|will|might|am|going|to))* (?:mess(?:ing)?(?: (?:it|this|things|something))? up"
    rf"|(?:do|doing|mak(?:e|ing)|say|saying) (?:{_SLIP})|break(?:ing)? (?:something|anything|it)|(?:press|click|hit)(?:ing)? (?:the wrong|something)(?: \w+)?)"
    rf"|what if i (?:mess(?: (?:it|this|things|something))? up|regret (?:it|this)|change my mind|(?:do|make) (?:{_SLIP})|(?:press|click|hit) (?:the wrong|something)(?: \w+)?)"
    r"|(?:estou|fico|to) (?:(?:com (?:muito )?medo|nervos[oa]|insegur[oa]|com receio) )(?:disso|com isso|de fazer isso)|(?:tenho|da) (?:muito )?medo (?:disso|de fazer isso)"
    r"|i am (?:(?:so|a bit|really|kind of|very) )?(?:afraid|scared|worried|nervous) (?:of|about) (?:doing )?(?:this|it|that)"
    r"|(?:posso|consigo|da para) (?:voltar atras|desfazer|mudar de ideia)(?: isso)? depois|can i (?:undo (?:it|this|that)|change my mind|go back) (?:later|after(?:wards)?)"
)

# No texto original: `clean` apaga o sinal, e "2+2" vira "2 2".
_SUM = re.compile(
    r"(?P<asks>(?:quanto (?:e|da|sao|seria|fica)|what is|what's|whats|how much is|calcula|calculate) )?"
    r"(?P<first>\d{1,6}) ?(?P<sign>\+|-|\*|x|/|÷|×|mais|menos|vezes|dividido por|plus|minus|times|divided by|over) ?"
    r"(?P<second>\d{1,6}) ?(?P<equals>=)?[?.! ]*"
)
_SIGN = {
    "mais": "+", "plus": "+", "menos": "-", "minus": "-", "vezes": "x", "times": "x", "*": "x", "×": "x",
    "dividido por": "/", "divided by": "/", "over": "/", "÷": "/",
}  # fmt: skip


def _fits(pattern: re.Pattern[str], text: str) -> bool:
    said = (clean(text), *clauses(text))
    return any(pattern.fullmatch(form) for each in said for form in (each, _LEAD.sub("", each)))


def _sum(text: str) -> str | None:
    """ "Quanto é 2+2": duas parcelas e mais nada. "10/12?" pode ser uma data, e "01310-100?" um CEP."""
    found = _SUM.fullmatch(fold(text).strip())
    if found is None:
        return None
    bare = not (found["asks"] or found["equals"])
    if bare and found["sign"] not in ("+", "*", "x"):
        return None
    first, second = Decimal(found["first"]), Decimal(found["second"])
    sign = _SIGN.get(found["sign"], found["sign"])
    if sign == "/" and second == 0:
        return t("small_talk.by_zero")
    if sign == "+":
        result = first + second
    elif sign == "-":
        result = first - second
    else:
        result = first * second if sign == "x" else first / second
    whole = result == result.to_integral_value()
    # Só os separadores do idioma: uma continha não é dinheiro.
    shown = f"{result:.0f}" if whole else format_brl(result).removeprefix("R$ ")
    return t("small_talk.sum", sum=f"{first} {sign} {second}", result=shown)


def answer(text: str) -> str | None:
    """A linha que responde, ou `None` se a mensagem não é conversa fiada."""
    if _fits(_AFRAID, text):
        return t("small_talk.afraid")
    if _fits(_AFFECTION, text):
        return t("small_talk.affection")
    if _fits(_PERSONAL, text):
        return t("small_talk.personal")
    return _sum(text)
