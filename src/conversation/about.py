"""Perguntas sobre o próprio assistente: quem é, o que faz, para que pede o CPF, se é seguro.

São as primeiras coisas que uma pessoa desconfiada pergunta, e antes do login a resposta era sempre
"não encontrei um CPF na sua mensagem". Valem em qualquer ponto da conversa: quem responde volta
depois à pergunta que estava em aberto.
"""

import re
from typing import Literal

from src.config import get_settings
from src.conversation.session import State
from src.i18n import t
from src.nlu.text import clauses, clean

Topic = Literal["who", "can", "safe", "cpf", "birthdate", "cep", "reais", "work", "limit"]


def _words(pattern: str) -> re.Pattern[str]:
    return re.compile(rf"(?<!\w)(?:{pattern})(?!\w)")


_WHO = _words(
    r"quem (?:e|sao|seria) (?:voce|voces|tu)|(?:com quem|quem) (?:eu )?(?:estou falando|falo|fala)"
    r"|(?:qual (?:e )?(?:o )?)?seu nome|(?:voce|voces|isso|isto|ai) e (?:um |uma |o |a )?"
    r"(?:robo|bot|humano|humana|pessoa|maquina|ia|gente|real|de verdade)"
    r"|(?:who|what) are you|who (?:am i|is this|are we)(?: (?:talking|speaking)(?: (?:to|with))?)?"
    r"|(?:what is )?your name"
    r"|(?:are you|is this|am i (?:talking|speaking) (?:to|with)) (?:a |an )?(?:real )?"
    r"(?:human|person|robot|bot|machine|ai|chatbot|real)"
)
# Só como frase inteira: "me ajuda a aumentar o limite" já diz com o quê.
_CAN = re.compile(
    r"(?:o que|oque|que)(?: e que| mais)? (?:voce|voces|tu|da para|posso|eu posso)(?: \w+){0,3}"
    r" ?(?:faz|fazem|fazer|sabe|sabem|resolve|resolvem|perguntar|pedir)(?: (?:aqui|por mim))?"
    r"|(?:com |em )?(?:o )?que (?:voce|voces) (?:pode|podem|consegue|conseguem)(?: me)? ajudar"
    r"|como (?:e que )?(?:isso|isto|voce|esse chat|o chat)? ?(?:funciona|pode me ajudar)"
    r"|(?:me )?ajud(?:a|e)(?: aqui| por favor)?|(?:preciso de|quero) ajuda"
    r"|what (?:else )?(?:can|do) you (?:do|help(?: me)? with|offer)(?: (?:here|for me))?"
    r"|what (?:else )?can i (?:do|ask|ask you)(?: here)?|how can you help(?: me)?"
    r"|how does (?:this|it) work|(?:please )?help(?: me)?(?: please)?|i need (?:some )?help"
)
_SAFE = _words(
    r"(?:e|sera que e) (?:segur[oa]|confiavel|golpe|serio|real|verdade)(?: mesmo)?"
    r"|posso (?:confiar|passar meus dados)|da para confiar"
    r"|is (?:this|it) (?:safe|secure|legit|legitimate|real|a scam|for real)"
    r"|(?:can|should|how can) i trust"
)
# "É golpe isso?", "é seguro passar meu cpf aqui?": aponta para cá, e não para uma ligação recebida.
_HERE = r"(?:isso|isto|aqui|ai|mesmo|(?:esse|este|o) (?:site|chat|banco)|this|here|this site)"
_SAFE_HERE = re.compile(rf"(?:{_SAFE.pattern})(?: {_HERE})*")
_SAFE_TO_TELL = _words(
    r"e segur[oa] (?:passar|dar|informar|colocar|digitar|usar|por|falar)"
    r"|(?:is it|is this) safe to (?:give|type|enter|use|share|put)"
)
_WHY = _words(r"por ?que|pq|para que|what (?:do you need|is) .* for|why|precisa\w* mesmo")
_WHAT_IS_A_CPF = _words(r"(?:o )?que (?:e|significa)(?: (?:o|um|esse|isso de))? cpf|what is (?:a |my |the )?cpf")
_WHAT_IS_A_CEP = _words(r"(?:o )?que (?:e|significa)(?: (?:o|um|esse|isso de))? cep|what is (?:a |my |the )?cep")
# As palavras do Brasil e do banco que a tela usa. Sem isto a resposta era o menu.
_GLOSSARY: dict[Topic, re.Pattern[str]] = {
    "reais": re.compile(
        r"(?:what (?:is|are|does)|what the hell is) (?:a |the )?(?:r|reais|brl|brazilian real|brazilian reais)(?: (?:mean|stand for))?"
        r"|(?:what|which) currency (?:is|are) (?:this|that|it|these|those|you using)(?: in)?"
        r"|(?:is|are) (?:this|that|it|these|those|the (?:limit|amounts?|values?)) (?:in )?(?:us |american )?"
        r"(?:dollars?|usd|pounds?|gbp|euros?)"
        r"|(?:e |mas )?(?:isso|esse valor|esses valores|(?:o|meu) limite) (?:e|esta|sao|estao) em (?:dolar(?:es)?|reais|real|euros?)(?: ou (?:em )?(?:dolar(?:es)?|reais|real|euros?))?"
        r"|(?:em )?(?:que|qual) moeda (?:e )?(?:essa|esta|isso|esse valor)"
    ),
    "work": re.compile(
        r"(?:what (?:is|are|does)|(?:o )?que (?:e|significa)) (?:a |an |the |um |o )?(?:clt|mei)(?: mean)?"
    ),
    "limit": re.compile(
        r"(?:what (?:is|does)|(?:o )?que (?:e|significa)) (?:a |um |o )?(?:credit limit|limite(?: de credito)?)(?: mean)?"
    ),
}
# Logo depois da pergunta, "what's that?" é sobre o que acabamos de pedir; "what's this?" é o site.
_WHAT_IS_THAT = re.compile(r"(?:(?:and|sorry|wait|e|mas) )?(?:what (?:is|are) (?:that|it|those)|(?:o )?que (?:e|seria) isso)")
_WHAT_IS_THIS = re.compile(
    r"(?:(?:so|hey|hi|hello|wait|e|mas|oi|ola) )?(?:(?:what|where) (?:is|am) (?:this|i)|(?:o )?que (?:site|lugar|chat) e (?:esse|este))"
    r"(?: (?:site|app|page|place|website|chat|thing))?(?: (?:about|exactly))?"
)
# Quem não é do Brasil, ou só quer olhar, não tem CPF nenhum para dar.
_NO_BRAZILIAN_ID = _words(
    r"(?:i am|i am not|not) (?:a |an )?(?:brazilian|from brazil|in brazil|american|british|indian|canadian|foreigner|european|tourist)"
    r"|(?:do not|never) (?:live|lived) in brazil|not have a brazilian|outside (?:of )?brazil"
    r"|nao (?:sou|moro)(?: \w+){0,2} (?:brasil|brasileir[oa])|sou estrangeir[oa]"
    r"|(?:try|test|see|use|open|start|the|a) (?:\w+ )?demo(?: (?:account|customer|user))?|demo (?:account|customer|user|login)"
    r"|(?:just )?(?:look|looking|browse|browsing) around|(?:just|only) (?:testing|browsing|looking)"
    r"|(?:log|sign) (?:me )?in as \w+"
)
# Quem não lembra o número, ou não quer dar o de verdade, tem outro caminho aqui.
_WITHOUT_CPF = _words(
    r"(?:nao|nem) (?:sei|lembro|me lembro|quero|vou|posso|gosto de)(?: \w+){0,5} cpf"
    r"|(?:esqueci|perdi)(?: \w+){0,3} cpf"
    r"|(?:do not|can not|will not|am not|forgot|lost|rather not|not comfortable)(?: \w+){0,5} cpf"
)
# "Não sei", quando a pergunta é o CPF.
_DOES_NOT_KNOW = re.compile(
    r"(?:eu )?nao (?:sei|lembro|me lembro)(?: (?:de cabeca|agora|nao|qual e))?|esqueci|nem ideia"
    r"|(?:i )?(?:do not|can not) (?:know|remember)(?: it)?|(?:i )?(?:lost|forgot)(?: it)?|no idea"
)
_NAMED: dict[Topic, re.Pattern[str]] = {
    "cpf": _words(r"cpf|documento|identidade|identity|tax id"),
    "birthdate": _words(r"data|nascimento|nasci|aniversario|idade|birth|birthday|age|born"),
    "cep": _words(r"cep|endereco|address|postal code|zip"),
}
_ASKED_IN: dict[State, Topic] = {
    State.COLLECTING_CPF: "cpf",
    State.COLLECTING_BIRTHDATE: "birthdate",
    State.SIGNUP_BIRTHDATE: "birthdate",
    State.SIGNUP_CPF: "cpf",
    State.SIGNUP_CEP: "cep",
}


def only_asks_if_safe(text: str) -> bool:
    """ "É golpe?" sozinho pergunta de nós. "Recebi um SMS, é golpe?" conta outra coisa."""
    said = clean(text)
    return _SAFE_HERE.fullmatch(said) is not None or _SAFE_TO_TELL.search(said) is not None


def refuses_the_cpf(text: str) -> bool:
    """ "Não quero passar meu CPF": tem um "não" e não recusa oferta nenhuma."""
    return _WITHOUT_CPF.search(clean(text)) is not None


def glossary(text: str) -> Topic | None:
    """ "What's R$?", "is that in dollars?", "o que é MEI?": a palavra, e não o serviço."""
    said = clean(text)
    return next((topic for topic, asked in _GLOSSARY.items() if asked.fullmatch(said)), None)


def topic_of(text: str, state: State) -> Topic | None:
    """Sobre o que é a pergunta, ou `None` se ela não é sobre o assistente."""
    said = clean(text)
    if only_asks_if_safe(text):
        return "safe"
    if _WHAT_IS_A_CPF.search(said) or _WITHOUT_CPF.search(said):
        return "cpf"
    if state is State.COLLECTING_CPF and _DOES_NOT_KNOW.fullmatch(said):
        return "cpf"
    if _WHAT_IS_A_CEP.search(said):
        return "cep"
    if word := glossary(text):
        return word
    if _ASKED_IN.get(state) in ("cpf", "cep") and _WHAT_IS_THAT.fullmatch(said):
        return _ASKED_IN[state]
    if state is State.COLLECTING_CPF and _NO_BRAZILIAN_ID.search(said):
        return "cpf"
    if state is State.COLLECTING_CPF and _WHAT_IS_THIS.fullmatch(said):
        return "who"
    if state in _ASKED_IN and _WHY.search(said):
        named = (topic for topic, pattern in _NAMED.items() if pattern.search(said))
        # "Por que precisa disso?" é sobre o que acabamos de pedir.
        return next(named, _ASKED_IN[state])
    if _SAFE.search(said) or _SAFE_TO_TELL.search(said):
        return "safe"
    if _WHO.search(said):
        return "who"
    return "can" if any(_CAN.fullmatch(clause) for clause in clauses(text)) else None


def describe(topic: Topic, state: State) -> str:
    settings = get_settings()
    text = t(f"about.{topic}", menu=t("menu.list"))
    if topic == "safe":
        return f"{text} {t('my_data.privacy')}"
    signing_in = state in (State.COLLECTING_CPF, State.COLLECTING_BIRTHDATE)
    if topic == "cpf" and signing_in and settings.demo_mode and settings.signup_enabled:
        # Fora da demonstração não há cliente de teste nem conta para criar.
        return f"{text} {t('about.cpf_demo')}"
    return text
