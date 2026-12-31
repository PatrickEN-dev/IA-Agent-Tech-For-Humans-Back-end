"""Perguntas com assunto claro que as regras gerais não leem, porque só fazem sentido na conversa.

"Por que não me deu mais?" e "essa é a resposta final?" chegam quase sempre com uma oferta ou um
cartão na tela, e recebiam "é só responder sim ou não": quem perguntou não foi ouvido. Aqui só se
reconhece a pergunta; quem a responde é o fluxo que tem os fatos.

Cada leitura compara a oração inteira. Um pedaço solto pegaria "por que preciso informar mais?" e "essa
é a minha resposta final", que são outra coisa.
"""

import re

from src.country import get_country
from src.nlu.lexicon import DIALECTS
from src.nlu.rules import is_question
from src.nlu.text import clauses, clean

_LEAD = (
    r"(?:(?:e|mas|so|but|and|ok|okay|then|well|wait|hey|sorry|entao|ai|ue|oi|please|por favor|nossa|poxa|now|agora"
    r"|tell me|me diz|me fala|esta(?: bem| bom)?|tudo bem|beleza|certo|alright|right|hm+) )*"
)
_TAIL = r"(?: (?:please|por favor|then|entao|hein|ne|ai|mesmo|really))*"


def _whole(*patterns: str) -> re.Pattern[str]:
    return re.compile(rf"{_LEAD}(?:{'|'.join(patterns)}){_TAIL}")


def _asks(pattern: re.Pattern[str], text: str) -> bool:
    return any(pattern.fullmatch(said) for said in (clean(text), *clauses(text)))


_MORE_OF_IT = r"(?: (?:limit|credit|money|than (?:that|this|it)|now|today|right now))?"
_MAIS_DISSO = r"(?: (?:limite|credito|dinheiro|(?:do )?que isso|para mim|agora|hoje))?"


def _why_not_more(money_names: str) -> re.Pattern[str]:
    low = rf"(?:only |just |so |apenas )?\d[\d ]*(?:k|mil|thousand)?(?: (?:{money_names}))?"
    return _whole(
        # "Why do you need more?" não reclama do valor: por isso o verbo precisa ser o de dar ou o de ter.
        r"(?:why|how come)(?: \w+){0,3} not(?: \w+){0,3} (?:give|gave|get|got|offer|offered|approve|approved|have|raise|lend|go|let)"
        rf"(?: \w+){{0,3}} (?:more|higher|bigger|a (?:higher|bigger) (?:limit|amount)){_MORE_OF_IT}",
        r"(?:why|how come) (?:not|no) (?:any )?(?:more|higher|bigger)(?: than (?:that|this))?",
        rf"(?:why|how come) (?:is it |did you (?:only |just )?give me )?(?:only|just) (?:that|this|that much|{low})",
        r"(?:why|how come)(?: (?:is|was|are))? (?:(?:it|that|this|my|the|your|credit|limit|offer|amount) )*(?:is )?so (?:low|little|small)",
        r"(?:por ?que|pq|como assim)(?: \w+){0,3} nao(?: \w+){0,3} (?:d(?:a|ao|ar|eu|eram)|liber\w+|aprov\w+|oferec\w+|ter|tenho|consigo|aument\w+)"
        rf"(?: \w+){{0,2}} (?:mais|maior){_MAIS_DISSO}",
        rf"(?:por ?que|pq) (?:nao )?(?:mais|maior)(?: (?:do )?que isso)?|(?:por ?que|pq) (?:so|apenas) (?:isso|isto|esse valor|{low})",
        r"(?:por ?que|pq)(?: (?:o|e|esta|foi|ficou|meu|esse|este|limite|valor|voces?|me|deram|deu|libera\w*))* tao (?:pouco|baixo)",
    )


_WHY_NOT_MORE = {code: _why_not_more(words.money_names) for code, words in DIALECTS.items()}

# Com a interrogação a pessoa estranha o valor. Sem ela, "só isso" e "that's all" encerram a conversa.
_IS_THAT_ALL = _whole(
    r"(?:e )?so isso(?: (?:tudo|mesmo))?|(?:e )?so (?:da|deu) isso", r"is (?:that|it) (?:it|all)", r"that is (?:it|all)", r"only that",
)  # fmt: skip
_FINAL = r"(?:final|last|definitive)(?: (?:answer|decision|word|offer|say|one))?"
_IS_IT_FINAL = _whole(
    rf"(?:is|was) (?:that|this|it) (?:(?:your|the|a|really) )*{_FINAL}",
    r"(?:is|was) (?:the|that|this|your) (?:decision|answer|offer) (?:final|definitive)",
    r"(?:is|was) (?:that|this|it) (?:really )?(?:the best|all|everything)(?: that)? you can (?:do|give|offer|approve)(?: (?:me|for me))?",
    r"(?:(?:essa|esta|esse|isso|a) )?(?:e|foi) (?:(?:a|o|sua|seu|mesmo) )*(?:resposta|decisao|palavra|oferta|valor) (?:final|definitiv[oa])",
    r"(?:(?:essa|esta|isso) )?e (?:a )?(?:sua )?ultima palavra",
    r"(?:(?:isso|essa|esta|a|sua) )?(?:(?:decisao|resposta) )?e (?:final|definitiv[oa])",
    r"(?:isso )?e (?:so isso|o maximo|tudo|o melhor)(?: o)? que (?:voces?|o banco) (?:podem?|consegue\w*)(?: (?:fazer|dar|oferecer|liberar))?(?: (?:por|para) mim)?",
    r"nao tem (?:mais |outro )?jeito",
)
_WHAT_NOW = _whole(
    r"(?:(?:what|now) )?(?:e )?agora(?: (?:(?:o )?que (?:eu )?(?:faco|devo fazer)|como (?:e que )?(?:eu )?fico|jose))?",
    r"(?:o )?que (?:eu )?(?:faco|devo fazer|acontece) agora|(?:quais (?:sao )?)?(?:os |as )?(?:meus |minhas )?(?:proximos passos|opcoes)",
    r"qual (?:e )?(?:o )?proximo passo",
    r"(?:so )?what now|now what|what next|what is next|what (?:happens|do i do|should i do) (?:now|next)|where do i go from here",
    r"(?:what are )?(?:my|the) (?:options|next steps?)|what is (?:my|the) next step",
)
_DONE_HERE = r"(?: (?:here|today|so far|now|aqui|hoje|agora|ate agora|ja|with you|com voce|in this (?:chat|conversation|session)|nesta conversa|nessa conversa))*"
_THE_CHAT = r"(?:our|this|the|my|a|essa|esta|nossa|minha|da|desta|dessa|de) (?:(?:nossa|minha) )?(?:chat|conversation|session|talk|day|conversa|sessao)"
_WHAT_I_DID = (
    r"(?:(?:de )?tudo |everything |all )?(?:that |what |(?:d?o )?que )?(?:(?:ja )?(?:i|we|eu|a gente|nos) )?(?:ja )?(?:have )?"
    r"(?:did|done|asked(?: for)?|talked about|discussed|happened|fiz|fizemos|fez|pedi|pedimos|conversamos|falamos|mudei|aconteceu)"
)
_WHOLE_DAY = r"(?:today|hoje|tudo|everything|it all|de hoje|do dia)"
_RECAP = _whole(
    rf"(?:list(?:a|e|ar)?|show(?: me)?|(?:me )?mostr(?:a|e|ar)(?: para mim)?) {_WHAT_I_DID}{_DONE_HERE}",
    rf"(?:(?:can|could|would) you |voce pode |pode |consegue )?(?:please )?(?:me )?(?:summari[sz]e|recap|sum up|resum(?:e|a|ir|o)|recapitul(?:a|e|ar))"
    rf"(?: for me| para mim| me)? (?:{_WHAT_I_DID}|{_THE_CHAT}|{_WHOLE_DAY}){_DONE_HERE}",
    r"(?:(?:can|could) (?:i|you) (?:get|have|give me|show me) |give me |show me |i want |i need |quero |queria |(?:voce )?pode (?:me )?(?:dar|fazer) |me (?:da|de|manda|mostra|faz) |faz |faca )?"
    rf"(?:a |an |um )?(?:quick |short |breve )?(?:summary|recap|resumo)(?: (?:of|de|do|da)? ?(?:{_WHAT_I_DID}|{_THE_CHAT}|{_WHOLE_DAY}))?{_DONE_HERE}",
    r"what (?:did|have) (?:i|we) (?:do|done|ask(?:ed)?(?: for)?)(?: (?:here|so far|with you))* ?(?:today|here|so far|in this (?:chat|conversation|session))",
    r"(?:o )?que (?:foi que )?(?:eu |a gente |nos )?(?:ja )?(?:fiz|fizemos|pedi|mudei)(?: aqui| com voce)?(?: (?:hoje|aqui|ate agora|nesta conversa|nessa conversa))",
)
_STAFF_OF_MINE = r"(?:gerente(?: (?:de conta|da conta|do banco))?|supervisor(?:a)?|consultor(?:a)?|assessor(?:a)?)"
_MY_MANAGER = _whole(
    r"(?:(?:voce |voces )?(?:pode|podem|poderia|da para|quero que voce|preciso que voce) )?"
    r"(?:fal(?:a|e|ar)|convers(?:a|e|ar)|lig(?:a|ue|ar)|avis(?:a|e|ar)|cham(?:a|e|ar)|pergunt(?:a|e|ar)|pass(?:a|e|ar)|pe(?:de|ca|dir)) "
    rf"(?:(?:com|para|pro|a|ao) )?(?:o |a )?(?:meu|minha|nosso|nossa|seu|sua) {_STAFF_OF_MINE}(?: (?:agora|hoje|por mim|sobre isso))*",
    r"(?:(?:can|could|will) you )?(?:talk|speak|call|ask|contact|get|tell) (?:to |with )?(?:my|our) (?:account |bank |branch )?manager(?: (?:now|for me|about (?:this|it)))*",
    # "Cadê meu gerente?" cobra a pessoa. "Quem é meu gerente?" só pergunta: ver `asks_who_my_manager_is`.
    rf"(?:cade|onde esta) (?:o |a )?(?:meu|minha|nosso|nossa) {_STAFF_OF_MINE}|where is my (?:account |bank |branch )?manager",
)
# Um caso aberto aqui gravaria um pedido que ninguém fez, e largaria a entrevista no meio.
_WHO_IS_MY_MANAGER = _whole(
    rf"(?:quem e|eu tenho|tenho) (?:o |a |um |uma )?(?:(?:meu|minha|nosso|nossa) )?{_STAFF_OF_MINE}",
    r"who is my (?:account |bank |branch )?manager|do i have (?:a |an )?(?:account |bank |branch )?manager",
)
_NUMBER = r"(?:telefone|whats ?app|zap|numero(?: de (?:telefone|contato|whatsapp))?|0800|sac|phone(?: number)?|(?:contact |support |customer service )?number|hotline|e ?mail)"
_OUR_PHONE = _whole(
    rf"(?:qual (?:e )?(?:o )?)(?:(?:seu|numero|numero do) )?{_NUMBER}(?: (?:de contato|para contato))?(?: (?:de |da |do |com |para (?:falar com|ligar para) )?(?:voces?|banco(?: agil)?|central|ai|atendimento|ligar|suporte))*",
    rf"(?:me )?(?:pass(?:a|e|ar)|da|de|manda|mande|fala|diz|informa)(?: ai)? (?:me )?(?:o |um |seu |o seu )?{_NUMBER}(?: (?:de|do|da) (?:voces?|banco|contato|atendimento|suporte))*",
    rf"(?:voces? )?(?:tem|existe|ha|teria)(?: (?:algum|um|o))? {_NUMBER}(?: (?:de contato|para (?:contato|ligar|falar(?: com (?:voces?|alguem))?)|que eu possa ligar))*(?: (?:ai|voces))?",
    r"(?:posso|consigo|da para|como (?:eu )?(?:faco para )?|(?:para )?onde (?:eu )?)(?: ?eu)? ?(?:ligar|ligo|telefonar|telefono)(?: (?:para|pro|no|ai))*(?: (?:voces?|o banco|banco|ai))?",
    rf"(?:what|which) is (?:your|the|the bank) (?:bank )?{_NUMBER}|(?:give|send|tell|show) me (?:your|a|the) {_NUMBER}",
    rf"(?:do you (?:guys )?have|have you got|is there|got) (?:a |an |any )?{_NUMBER}(?: (?:(?:that )?i can (?:call|ring|text)|to (?:call|ring|contact you)|for (?:the bank|you|support|contact)|for me to call))*",
    r"(?:can|could|may) i (?:call|phone|ring|text) (?:you|the bank)(?: (?:guys|instead|directly))?|(?:how|where) (?:can|do) i (?:call|phone|ring) (?:you|the bank)",
)

_INSULT = r"ladr(?:ao|oes)|bandid[oa]s?|safad[oa]s?|golpistas?|picaretas?|vigaristas?|incompetentes?|mentiros[oa]s?|inuteis"
_INSULT_EN = r"thie(?:f|ves)|crooks?|robbers?|scammers?|liars?|criminals?|clowns|idiots|jerks|incompetent|useless"
# "Estou com raiva do meu chefe": a pessoa não está falando de nós.
_AT_SOMEONE_ELSE = r"(?! (?:d[eoa]s?|com|n[oa]s?|at|with|about) (?:(?:o|a|os|as|the) )?(?:meu|minha|meus|minhas|my|ex|outro|other|chefe|boss)(?!\w)(?! (?:banco|bank)(?!\w)| limite| limit))"
_ANGRY = re.compile(
    r"(?<!\w)(?:"
    rf"(?:voces?|isso|esse banco|este banco|o banco) (?:sao|e|so tem|nao passam? de|parecem?) (?:(?:um|uns|uma|umas|bando|cambada|corja|de|tudo|todos|muito|mesmo) )*(?:{_INSULT})"
    rf"|(?:seus?|suas?|bando de|cambada de|corja de|banco(?: de)?) (?:{_INSULT})"
    rf"|you (?:(?:are|guys|people|all|just|a|an|the|bunch|bloody|damn|fucking|lot|of|total|absolute|nothing|but|worst) )*(?:{_INSULT_EN})"
    r"|(?:voces?|esse banco|este banco|o banco) (?:sao|e) (?:uma |um )(?:vergonha|piada|lixo|palhacada|absurdo|porcaria)"
    r"|you (?:guys |people |all )?are (?:such )?(?:a )?(?:\w+ )?(?:disgrace|joke|disgusting|pathetic|the worst)"
    rf"|(?:bunch|gang|pack) of (?:\w+ )?(?:{_INSULT_EN})"
    r"|que (?:absurdo|palhacada|raiva|odio)|(?:isso|isto) e (?:um |uma )?(?:absurdo|palhacada|ridiculo|roubo|vergonha|falta de respeito)"
    rf"|(?:voces?|o banco) (?:deviam?|deveriam?) ter vergonha|estou (?:muito |bem )?(?:put[oa]|furios[oa]|irritad[oa]|revoltad[oa]|com (?:muita )?raiva){_AT_SOMEONE_ELSE}"
    r"|(?:this|that|it) is (?:\w+ )?(?:ridiculous|outrageous|unacceptable|a disgrace|disgraceful|bullshit|robbery|a rip ?off)"
    rf"|you should be ashamed|shame on you|i am (?:\w+ )?(?:furious|angry|livid|pissed(?: off)?|fuming){_AT_SOMEONE_ELSE}|(?:what the hell|wtf)"
    r")(?!\w)"
)


def asks_why_not_more(text: str, *, shows_an_amount: bool = True) -> bool:
    """ "Por que só isso?", "why didn't you give me more?": a queixa é o valor.

    "Só isso?" não diz do que fala: só é sobre o valor com um na tela.
    """
    if _asks(_WHY_NOT_MORE[get_country().code], text):
        return True
    return shows_an_amount and "?" in text and _asks(_IS_THAT_ALL, text)


def asks_if_final(text: str) -> bool:
    return _asks(_IS_IT_FINAL, text)


def asks_what_now(text: str) -> bool:
    """ "E agora?": quer o próximo passo, e não ouvir a última resposta de novo."""
    return _WHAT_NOW.fullmatch(clean(text)) is not None


def asks_for_a_recap(text: str) -> bool:
    return _asks(_RECAP, text)


def asks_for_my_manager(text: str) -> bool:
    """ "Fala com meu gerente" pede uma pessoa. "Meu gerente falou para eu aumentar" conta algo."""
    return _asks(_MY_MANAGER, text)


def asks_who_my_manager_is(text: str) -> bool:
    return is_question(text) and _asks(_WHO_IS_MY_MANAGER, text)


def asks_for_our_phone(text: str) -> bool:
    """O telefone do banco. "Mudei de telefone" é o do cliente."""
    return _asks(_OUR_PHONE, text)


def sounds_angry(text: str) -> bool:
    """Raiva dirigida a nós. O ladrão de "um ladrão levou meu cartão" é outro."""
    return _ANGRY.search(clean(text)) is not None
