"""Perguntas sobre o próprio assistente: quem é, o que faz, para que pede o documento, se é seguro.

São as primeiras coisas que uma pessoa desconfiada pergunta, e antes do login a resposta era sempre
"não encontrei um CPF na sua mensagem". Valem em qualquer ponto da conversa: quem responde volta
depois à pergunta que estava em aberto.
"""

import re
from typing import Literal

from src.config import get_settings
from src.conversation.session import State
from src.country import get_country
from src.i18n import t
from src.nlu.rules import is_question
from src.nlu.text import clauses, clean

Topic = Literal[
    "who", "can", "safe", "built", "decide", "data",
    "cpf", "birthdate", "cep", "reais", "work", "limit", "bank",
]  # fmt: skip


def _words(pattern: str) -> re.Pattern[str]:
    return re.compile(rf"(?<!\w)(?:{pattern})(?!\w)")


_WHO = _words(
    r"quem (?:e|sao|seria) (?:voce|voces|tu)|(?:com quem|quem) (?:eu )?(?:estou falando|falo|fala)"
    r"|(?:qual (?:e )?(?:o )?)?seu nome|(?:voce|voces|isso|isto|ai) e (?:um |uma |o |a )?"
    r"(?:robo|bot|humano|humana|pessoa|maquina|ia|gente|real|de verdade)"
    # "What are you able to do?" pergunta o que ele faz.
    r"|(?:who|what) are you(?! (?:able|for|good|offering))|who (?:am i|is this|are we)(?: (?:talking|speaking)(?: (?:to|with))?)?"
    r"|(?:what is )?your name"
    r"|(?:are you|is this|am i (?:talking|speaking) (?:to|with)) (?:a |an )?(?:real )?"
    r"(?:human|person|robot|bot|machine|ai|chatbot|real)"
    r"|is there (?:a |an )?(?:real |actual )?(?:human|person|someone|somebody) (?:behind|there|reading)"
    r"|(?:isso|isto|esse|este|aqui) (?:aqui )?e (?:um )?banco (?:real|de verdade)"
)
# "Isso é ligado a um banco de verdade?" quer saber se há dinheiro do outro lado, e não quem responde.
_REAL_BANK = _words(
    r"(?:connected|linked|tied|attached|hooked up|plugged in|integrated)(?: \w+)? (?:to|into|with) (?:a |an |any |some |my )?(?:(?:real|actual|live) )?(?:bank|bank account)"
    r"|(?:ligad[oa]|conectad[oa]|vinculad[oa]|integrad[oa]|faz parte|e) (?:a|ao|com|em|no|de|do) (?:um |algum |o )?(?:banco|conta) (?:real|de verdade|verdadeir[oa]|que existe)"
    r"|(?:ligad[oa]|conectad[oa]|vinculad[oa]|integrad[oa]) (?:a|ao|com|em) (?:um |algum )?banco"
    r"|are you (?:guys )?(?:even )?(?:a |an )?(?:real|actual|licensed) bank|voces? (?:sao|e) (?:mesmo )?(?:um )?banco (?:mesmo|real|de verdade)"
    r"|(?:e|tem|usa|mexe com|is (?:it|this|that|there)|does (?:it|this) use) (?:any )?(?:dinheiro (?:real|de verdade)|(?:real|actual) money)"
)
# "Meu cartão está ligado à minha conta no banco" conta algo da pessoa. "Não" ali negaria o que ela disse.
_ABOUT_MYSELF = _words(r"i|my|eu|meu|minha|trabalho|tenho")
# Quem avalia o projeto pergunta disto antes de pedir limite. Só como oração inteira: "who made this
# purchase?" e "how do you decide my score?" são sobre a conta.
def _project(pattern: str) -> re.Pattern[str]:
    return re.compile(rf"(?:(?:so|and|but|hey|e|mas|entao) )?(?:{pattern})(?: (?:exactly|here|aqui))?")


_THIS = r"(?:you|this|it|(?:this|the) (?:site|app|bot|chat|chatbot|assistant|demo|project|thing|website))"
_ISTO = r"(?:voce|isso|isto|(?:esse|este|o) (?:site|app|chat|robo|assistente|projeto|sistema))"
_AI = r"chat ?gpt|gpt|claude|gemini|openai|anthropic|llama|(?:an? )?(?:llm|language model)|(?:um )?modelo de (?:linguagem|ia)"
_BUILT = _project(
    rf"who (?:built|made|created|designed|developed|programmed|coded|is behind) {_THIS}"
    rf"|how (?:was|were|is|are) {_THIS} (?:built|created|developed|trained|programmed)|how (?:was|were) {_THIS} made"
    r"|(?:what|which) (?:ai|llm|model|ai model|language model|tech stack|stack|technology)"
    rf" (?:(?:are|do) you (?:using|use|run on|based on|built on)|is (?:behind )?{_THIS}|powers {_THIS})"
    rf"|(?:are you|is {_THIS}|do you) (?:using |use |based on |powered by |running on |run on |just )?(?:{_AI})"
    r"|(?:what is|tell me about) (?:your|the) (?:tech )?stack"
    rf"|quem (?:te (?:criou|fez|construiu|desenvolveu|programou)|(?:criou|construiu|desenvolveu|programou) {_ISTO})"
    rf"|como {_ISTO} foi (?:feit[oa]|criad[oa]|construid[oa]|desenvolvid[oa]|programad[oa])"
    rf"|(?:qual|que) (?:e o )?(?:modelo|ia|llm)(?: de (?:ia|linguagem))? (?:que )?{_ISTO} (?:usa|roda)"
    rf"|{_ISTO} (?:usa|e|roda) (?:o )?(?:{_AI})"
)
_DECIDE = _project(
    r"how (?:do|does) (?:you|it|this|the (?:bank|assistant)) (?:decide|make (?:your |the |its )?decisions?)"
    r"|how are (?:the |your |credit )*decisions made|who (?:decides|makes the decisions?)"
    r"|como (?:e que )?(?:voces?|o banco) (?:decidem?|tomam? (?:a |as )?decis(?:ao|oes))"
    r"|como (?:a decisao e tomada|as decisoes sao tomadas)|quem (?:e que )?(?:decide|toma a decisao)"
)
_DATA = _project(
    r"what (?:happens|do you do|will you do) (?:to|with) my (?:data|messages|info|information)"
    r"|where (?:does|do|is) my (?:data|messages|info|information)(?: (?:go|stored|kept))?"
    r"|voces? (?:guardam?|salvam?|gravam?|armazenam?) (?:o que eu (?:escrevo|digito|falo)|(?:as )?(?:minhas )?(?:mensagens|conversas))"
    r"|para onde vao (?:os )?meus dados"
)
# Só como frase inteira: "me ajuda a aumentar o limite" já diz com o quê.
_CAN = re.compile(
    r"(?:o que|oque|que)(?: e que| mais)? (?:voce|voces|tu|da para|posso|eu posso)(?: \w+){0,3}"
    r" ?(?:faz|fazem|fazer|sabe|sabem|resolve|resolvem|perguntar|pedir)(?: (?:aqui|por mim))?"
    r"|(?:com |em )?(?:o )?que (?:voce|voces) (?:pode|podem|consegue|conseguem)(?: me)? ajudar"
    r"|como (?:e que )?(?:isso|isto|voce|esse chat|o chat)? ?(?:funciona|pode me ajudar)"
    r"|(?:me )?ajud(?:a|e)(?: aqui| por favor)?|(?:preciso de|quero) ajuda"
    r"|what (?:else )?(?:can|do) you (?:actually |really )?(?:do|help(?: me)? with|offer)(?: (?:here|for me))?"
    r"|what are you (?:able to do|for|good (?:at|for))"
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
# O mesmo em uma conta americana. Lá também se pergunta do número que o banco nunca pede, e "social
# security" sozinho fica de fora: é uma renda.
_ID = (
    r"(?:(?:customer|client) )?id(?: (?:number|do cliente))?|cpf|ssn|itin|tax(?:payer)? id"
    r"|social security number|my social(?! security| media)"
)
_WITHOUT_ID = _words(
    rf"(?:nao|nem) (?:sei|lembro|me lembro|quero|vou|posso|encontro|acho)(?: \w+){{0,5}} (?:{_ID})"
    rf"|(?:esqueci|perdi)(?: \w+){{0,3}} (?:{_ID})"
    r"|(?:do not|can not|will not|am not|forgot|lost|rather not|not comfortable)(?: \w+){0,5}"
    rf" (?:{_ID})"
)
_ABOUT_THE_ID = _words(
    rf"(?:o )?que (?:e|significa)(?: (?:o|um|esse|meu))? (?:{_ID})|(?:what|where) is (?:a |my |the )?(?:{_ID})"
    rf"|(?:why|por que|para que|pra que)(?: \w+){{0,5}} (?:{_ID})"
    r"|(?:where|how) (?:do|can|would|will) i (?:find|get|see|know)(?: \w+){0,3} id"
    r"|(?:onde|como) (?:eu )?(?:acho|encontro|vejo|descubro|consigo)(?: \w+){0,3} id"
    r"|(?:do|does|will|are|is|should|must)(?: \w+){1,6} (?:ssn|itin|social security number)"
    r"|voces? (?:precisam?|querem?|pedem?)(?: \w+){0,4} (?:ssn|itin|social security)"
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


def _signs_in_with_an_id() -> bool:
    return get_country().document_kind == "customer_id"


def refuses_the_cpf(text: str) -> bool:
    """ "Não quero passar meu CPF": tem um "não" e não recusa oferta nenhuma."""
    refusal = _WITHOUT_ID if _signs_in_with_an_id() else _WITHOUT_CPF
    return refusal.search(clean(text)) is not None


def glossary(text: str) -> Topic | None:
    """ "What's R$?", "is that in dollars?", "o que é MEI?": a palavra, e não o serviço."""
    said = clean(text)
    return next((topic for topic, asked in _GLOSSARY.items() if asked.fullmatch(said)), None)


def _asks(pattern: re.Pattern[str], text: str) -> bool:
    return any(pattern.fullmatch(clause) for clause in clauses(text))


def asks_how_we_decide(text: str) -> bool:
    return _asks(_DECIDE, text)


def topic_of(text: str, state: State) -> Topic | None:
    """Sobre o que é a pergunta, ou `None` se ela não é sobre o assistente."""
    said = clean(text)
    if only_asks_if_safe(text):
        return "safe"
    if _WHAT_IS_A_CPF.search(said) or refuses_the_cpf(text):
        return "cpf"
    if _signs_in_with_an_id() and _ABOUT_THE_ID.search(said):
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
    if _asks(_BUILT, text):
        return "built"
    if _asks(_DECIDE, text):
        return "decide"
    if _asks(_DATA, text):
        return "data"
    if _REAL_BANK.search(said) and (is_question(text) or not _ABOUT_MYSELF.search(said)):
        return "bank"
    if _WHO.search(said):
        return "who"
    return "can" if _asks(_CAN, text) else None


def describe(topic: Topic, state: State, *, model: str | None = None) -> str:
    """`model` é o que está ligado agora, e só entra na resposta sobre como isto foi feito."""
    settings = get_settings()
    score = get_country().policy.review_min_score
    text = t(f"about.{topic}", menu=t("menu.list"), score=score)
    if topic == "built":
        return f"{text} {t('about.model_on', model=model) if model else t('about.model_off')}"
    if topic in ("safe", "data"):
        return f"{text} {t('my_data.privacy')}"
    signing_in = state in (State.COLLECTING_CPF, State.COLLECTING_BIRTHDATE)
    if topic == "cpf" and signing_in and settings.demo_mode and settings.signup_enabled:
        # Fora da demonstração não há cliente de teste nem conta para criar.
        return f"{text} {t('about.cpf_demo')}"
    return text
