"""Perguntas que a palavra do assunto não decide sozinha: limite, score, decisão e andamento.

"Limite" aparece em pedido de aumento, em reclamação, em conversa com o atendente e em
comentário. Quando a palavra solta decidia, tudo isso virava consulta de limite. Aqui o
assunto só conta com uma construção em volta dele:

- **consulta**: um verbo de ver ou saber, ou uma pergunta de valor, na mesma oração;
- **motivo**: o que o banco decidiu E uma palavra de causa, em qualquer lugar da mensagem;
- **andamento**: um pedido que já foi feito E uma palavra de espera ou de resultado.

As duas últimas olham a mensagem inteira porque as pessoas separam os dois lados: "denied. no
explanation, nothing" e "pedi aumento faz dias, cadê a resposta?".
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass

from src.nlu.lexicon import alternatives


@dataclass(frozen=True)
class Said:
    """Uma oração, e se ela pergunta."""

    text: str
    asks: bool
    # Fala do limite de outra pessoa ou recusa o assunto: não consulta nada.
    ignored: bool = False


LIMIT = r"limites?|limits?"
SCORE = (
    r"e?scores?|pontuacao|pontos de credito|(?:credit|my|meu) rating|credit (?:points|standing)"
    r"|nota de credito"
)
# O que mostra a tela de limite: o total, o que sobra e quanto dá para gastar.
_BALANCE = rf"{LIMIT}|credito(?! imobiliario)|credit(?! cards?| scores?| rating| standing| points)|credit line|saldo|balance(?! sheet)|disponivel"

# Limite que não é o do cartão: o de velocidade, o de idade, o de caracteres, o de uma conta alheia.
OTHER_LIMIT = alternatives(
    r"(?:speed|age|time|weight|word|character|size|data|baggage|luggage|alcohol) limits?"
    r"|limites? (?:de |da |do )?(?:velocidade|idade|tempo|peso|caracteres|bagagem|alcool|dados)"
    r"|(?:no|without|off|sem|city) limits?|limite da (?:paciencia|razao)"
)

# ------------------------------------------------------------------ consulta

_SEE = (
    r"ver|veja|olhar|olha|consultar|consulta|consulte|mostrar|mostra|mostre|checar|checa|verificar"
    r"|verifica|verifique|conferir|confere|informar|informa|informe|dizer|diz|diga|falar|fala|fale"
    r"|passa|passar|lembrar|lembra|puxar|puxa|puxe|acessar|visualizar|achar|encontrar|descobrir"
    r"|see|show|check|view|tell|remind|look up|look at|find|find out|pull up|confirm|verify|display|get"
)
# "Eu sei meu limite" conta; "quero saber" e "let me know" perguntam.
_LEARN = (
    r"(?:quero|queria|preciso|precisava|gostaria(?: de)?|desejo|so|como|para|da para|posso|pode|consigo) (?:\w+ )?(?:saber|entender)"
    r"|(?:want|wanted|like|love|need|let me|do you|can i|could i|how do i|just)(?: \w+)?(?: to)? know"
    r"|wondering|i wonder|curious|curios[oa]|curiosidade|duvida"
    # Não saber é a forma mais comum de perguntar.
    r"|(?:nao|nunca|nem) (?:sei|lembro|faco ideia|me lembro)|esqueci|(?:not|never|hardly) (?:\w+ )?(?:know|remember|sure)|forgot|no idea"
    r"|number|figure|valor|numero|quantia"
)
_VALUE_WORD = (
    r"qual|quais|quanto|quanta|quantos|quantas|cade"
    r"|how much|how many|how high|how low|how big|how is|how are|how good|how bad|where is|where are"
)
# "What is my limit" pergunta o valor; "what happens to my limit if..." pergunta outra coisa.
_WHAT_IS = r"what(?: (?:is|was|are|would|s|will))?(?: (?:be|my|the|your|our|current|exact|actual|total|full|available)){0,4}"
_OWN = r"meu|meus|minha|my|mine|our|nosso|tenho|temos|i have|i got|we have|have i|me resta|me sobra"
# Mudança no meio da pergunta: ela não é mais sobre quanto é.
_CHANGES = alternatives(
    r"aument\w+|sub(?:ir|iu|a|iram|indo)|baix(?:ar|ou|aram|e|a|ando)|diminu\w+|reduz\w+|cort(?:ar|ou|aram|e)|cancel\w*"
    r"|mud(?:ar|ou|aram|e|a)|liber\w+|aprov\w+|quem|demora\w*"
    r"|rais(?:e|ed|ing)|increas\w+|lower\w*|reduc\w+|decreas\w+|cut|approv\w+|who|changed?|cancel\w*|bump\w*"
)
# "Quando meu limite volta?" pergunta uma data. No meio da frase ("quando abri a conta") não.
_ASKS_WHEN = re.compile(r"(?:(?:e|and|but|mas|so) )?(?:quando|when)(?!\w)")
# Quem já viu, ou vai ver depois, não está pedindo para ver.
_NOT_NOW = re.compile(
    r"(?<!\w)(?:vou|vamos|fui|ia|acabei de|i will|we will|i am going to|i was|i already|i just|i have already) (?:\w+ )?$"
)
# "Tem como dar um jeito no meu limite?" pede alguma coisa, e não é consultar.
_ABILITY = alternatives(
    r"tem como|teria como|da para|pode|podem|poderia|poderiam|consegue|conseguem|teriam|possivel|possible"
    r"|(?:can|could|would|will|may) (?:you|i|we|it|the)"
)


def _near(first: str, second: str, gap: int) -> re.Pattern[str]:
    return re.compile(rf"(?<!\w)({first})(?: \w+){{0,{gap}}}? ({second})(?!\w)")


def _lookups(subject: str) -> tuple[re.Pattern[str], ...]:
    return (
        _near(rf"{_SEE}|{_LEARN}", subject, 5),
        _near(_VALUE_WORD, subject, 5),
        re.compile(rf"(?<!\w)({_WHAT_IS}) ({subject})(?!\w)"),
        # "Meu limite tá em quanto", "my limit is how much", "limite atual qual é".
        _near(subject, r"quanto|quantos|qual|how much|how many", 6),
        # "Where my score stands", "what my limit is".
        re.compile(rf"(?<!\w)(where|what) (?:my |the |our )({subject}) (?:is|stands?|sits?|are|at)(?!\w)"),
    )


_LIMIT_LOOKUPS = _lookups(_BALANCE)
_SCORE_LOOKUPS = _lookups(SCORE)
_LIMIT_SAID = alternatives(_BALANCE)
_SCORE_SAID = alternatives(SCORE)
_OWNED = alternatives(_OWN)
# "E quanto tá agora?": pergunta o valor de algo que ficou na outra oração.
_BARE_VALUE_QUESTION = re.compile(
    r"(?:(?:e|and|but|mas|so|entao|now|agora|hoje) )*"
    r"(?:(?:quanto|qual)(?: que)?(?: (?:e|esta|ficou|eu tenho|tenho|sobrou|sobra|resta|seria|ele|agora|hoje|mesmo|atual|o|valor))*"
    r"|(?:how much|what) (?:is it|it is|do i have|have i got|is left|is mine)(?: (?:now|today|left|at|currently|right now))*"
    r"|(?:o |a )?(?:meu|minha)(?: (?:e|esta|ta|em|quanto|agora|hoje))*|(?:what about |how about )?mine)"
)
_MINE = alternatives(r"mine|o meu|a minha")
# Quanto cabe no cartão, sem a palavra "limite".
_ROOM_ON_THE_CARD = re.compile(
    r"(?<!\w)(?:(quanto|quanta) (?:\w+ ){0,5}?(gastar|gasto|comprar|usar|disponivel|livre|sobr\w+|rest\w+|falta)"
    r"|(how much|what) (?:\w+ ){0,5}?(spend|charge|put on|use on|left on|available|left over|remaining|to spend)"
    r"|(max|maximum|maximo|teto|ceiling|cap) (?:\w+ ){0,5}?(card|cartao|gastar|spend|charge))(?!\w)"
)
_CARD_NEARBY = alternatives(
    r"cartao|card|credito|credit|limite?|gastar|spend|comprar|buy|compras|purchases?|shopping"
)
_OTHER_ACCOUNT = alternatives(
    r"pix|transfer\w*|saque|sacar|withdraw\w*|boletos?|bill|fatura|loan|emprestimo|divida|debt|owe"
    r"|devo|conta corrente|savings|poupanca"
)


def _looks_up(patterns: Sequence[re.Pattern[str]], clause: str) -> tuple[str, ...]:
    for pattern in patterns:
        match = pattern.search(clause)
        if match and not _NOT_NOW.search(clause[: match.start()]):
            return tuple(term for term in match.groups() if term)
    return ()


def asks_the_limit(said: Sequence[Said]) -> tuple[str, ...]:
    """As palavras que mostram uma consulta de limite, ou nada."""
    for clause in said:
        if clause.ignored or OTHER_LIMIT.search(clause.text) or _OTHER_ACCOUNT.search(clause.text):
            continue
        subject = _LIMIT_SAID.search(clause.text)
        if subject:
            if not _CHANGES.search(clause.text) and not _ASKS_WHEN.match(clause.text):
                if terms := _looks_up(_LIMIT_LOOKUPS, clause.text):
                    return terms
                # "Meu limite dá pra isso?", "do I have enough limit?"
                able = _ABILITY.search(clause.text[: subject.start()])
                if clause.asks and not able and (owned := _OWNED.search(clause.text)):
                    return owned.group(), subject.group()
        elif (clause.asks or _LOOKUP_VERB.search(clause.text)) and _CARD_NEARBY.search(clause.text):
            if (room := _ROOM_ON_THE_CARD.search(clause.text)) and not _CHANGES.search(clause.text):
                return tuple(term for term in room.groups() if term)
    return ()


_LOOKUP_VERB = alternatives(rf"{_SEE}|{_LEARN}")


def asks_the_score(said: Sequence[Said]) -> tuple[str, ...]:
    """Qualquer pergunta sobre o score serve: a tela diz quanto é e como ele funciona."""
    for clause in said:
        subject = _SCORE_SAID.search(clause.text)
        if subject is None or clause.ignored:
            continue
        if clause.asks:
            return (subject.group(),)
        if terms := _looks_up(_SCORE_LOOKUPS, clause.text):
            return terms
    return ()


def asks_the_value_apart(said: Sequence[Said], *, score: bool) -> tuple[str, ...]:
    """ "Baixaram meu limite? quanto tá agora", "o score vai até mil, né? o meu tá em quanto"."""
    subject = _SCORE_SAID if score else _LIMIT_SAID
    named = next((match for clause in said if (match := subject.search(clause.text))), None)
    if named is None:
        return ()
    for clause in said:
        if subject.search(clause.text):
            continue
        if _BARE_VALUE_QUESTION.fullmatch(clause.text) and (clause.asks or " " in clause.text):
            return clause.text, named.group()
        if clause.asks and _MINE.search(clause.text):
            return _MINE.search(clause.text).group(), named.group()  # type: ignore[union-attr]
    return ()


_ONLY_FRAMES_THE_SUBJECT = frozenset(
    """
    o a os as um uma de do da meu meus minha minhas my the our your nosso no na em on of for
    atual atuais current total available disponivel hoje today now agora ver view check consultar
    consulta see show saber quero want please por favor cartao card credito credit e and ai entao
    oi ola hi hello bom boa dia tarde noite obrigado thanks
    """.split()
)


def is_only_the_subject(whole: str) -> bool:
    """ "Meu limite", "credit limit please": a mensagem inteira é o assunto, e isso é pedir."""
    rest = _SCORE_SAID.sub(" ", _LIMIT_SAID.sub(" ", whole))
    return rest != whole and all(word in _ONLY_FRAMES_THE_SUBJECT for word in rest.split())


# ------------------------------------------------------------------ motivo

# O que o banco decidiu, nas formas em que se conta ou se pergunta.
_DECIDED = alternatives(
    r"negad[oa]s?|negaram|negou|negarem|negativa|neguem|recusad[oa]s?|recusaram|recusou|recusarem|recusa|recusas"
    r"|reprovad[oa]s?|reprovaram|reprovou|reprovarem|reprovacao|indeferid[oa]s?|indeferiram|indeferiu|indeferimento"
    r"|rejeitad[oa]s?|rejeitaram|rejeitou|rejeicao|barrad[oa]s?|barraram|barrou"
    r"|aprovad[oa]s?|aprovaram|aprovou|aprovarem|aprovassem|aprovariam|aprovaria|aprovacao"
    r"|liberaram|liberou|liberado|(?:nao|so) (?:me )?(?:deram|passou|passei|passaram|autorizaram|concederam)"
    r"|(?:disseram|falaram|disse|deu|deram) (?:que )?(?:um )?nao|decisao|veredito|(?:foi|cai\w*|para|em) analise"
    r"|denied|denial|deny|denying|reject|rejected|rejection|refuse|refused|refusal|decline|declined|declining"
    r"|(?:turn|turned|turning|knocked|knock|shot)(?: \w+)? (?:down|back)|approve|approved|approval|approving"
    r"|accept|accepted|not (?:pass|get it|qualify|good enough)|(?:said|say|saying|told|get|got|was|a|the|big|your) no"
    r"|unsuccessful|decision|outcome|verdict|(?:under|in|into|to|for|manual|human) review"
)
_CAUSE = alternatives(
    r"por que|(?:e|mas|foi|so|entao) porque|pq|por qual|motivos?|razao|razoes|criterios?|logica|justificativa|justifica|justifique"
    r"|com base em|baseado em|baseou|basearam|por causa|por conta d[eoa]|causa|causou|culpa|explica\w*|explique\w*"
    r"|(?:quero|queria|preciso|gostaria de|consigo|para|me ajuda a|nao) (?:entender|entendi|entendo)|pesou|pesaram|contou|influenciou|atrapalhou|faltou|faltava|impediu"
    r"|o que (?:houve|aconteceu|deu errado|foi que|levou|fez|tem de errado)|qual (?:foi |era |e )?o problema|como assim"
    r"|why|how come|reasons?|reasoning|explain|explanation|(?:to|not|me|can|really) understand|criteria|criterion|logic|rationale"
    r"|on what|based on|basis|grounds|because of|due to|was it (?:the|my|because)|is it (?:the|my|because)"
    r"|what (?:is |was |went |did i do )?(?:the )?(?:wrong|problem|issue|matter|happened|counted|made you|caused|led|stopped)"
    r"|held against|fault|killed|cost me|to blame|weighed|factors?"
)
# A compra recusada na loja é assunto do cartão, não da análise de limite.
_CARD_USE = alternatives(
    r"compras?|purchases?|payments?|pagamentos?|transac\w+|transactions?|maquininha|na loja|at the (?:store|shop|till|checkout)"
    r"|pix|emprestimos?|loans?|mortgage|financiamento"
)
# A demora tem palavra de causa e é andamento: "por que tá demorando?".
_DELAY = alternatives(
    r"demor\w+|taking|takes? (?:so |this |that )?long|so long|delay\w*|atras\w+|slow|lento|parad[oa]|stuck"
)
# O que mudaria a resposta: "se eu ganhasse mais, vocês aprovariam?".
_IF = alternatives(r"se|caso|if|suppose|had i|with a|com um|com uma")
_WOULD_CHANGE = alternatives(
    r"(?:teriam?|tinham?|iam|ia|iriam?) (?:\w+ )?(?:aprovad\w+|aprovar|liberad\w+|liberar|aceit\w+|sido|dado|mudado|passado|diferente)"
    r"|aprovariam?|aprovavam|liberariam?|liberavam|mudaria|mudava|seria (?:outr[oa]|diferente|aprovad[oa])"
    r"|would (?:have|you have|it have|i have|they have|that have|the|your|it be|i be|i get|that change|it change|that make|it make)"
    r"|(?:any|be) different|have (?:approved|accepted|said yes|passed)"
)
_ASKS_TO_ASK = alternatives(r"pedir|pedisse|solicitar|ask|asked for more|request|apply")
# O que fazer para passar da próxima vez.
_WHAT_TO_DO = alternatives(
    r"o que (?:e que )?(?:eu )?(?:\w+ )?(?:tenho (?:que|de)|preciso|precisaria|devo|deveria|posso|poderia|falta|faltaria|da para|fazer|faco|melhorar|mudar)"
    r"|como (?:eu )?(?:faco|posso|consigo)"
    r"|what (?:\w+ ){0,3}?(?:should|can|could|must|do|would|to|need|needs) (?:\w+ ){0,3}?(?:do|change|improve|fix|be|have|need|work on)"
    r"|how (?:do|can|could|should) i"
)
_NEXT_TIME = alternatives(
    r"(?:da |na )?proxima(?: vez)?|(?:voces |me )?(?:aprovarem|aprovem|aprovado|liberarem|aceitarem)|ser aprovad[oa]|passar na analise"
    r"|next time|(?:get|be|getting|being) (?:approved|accepted)|(?:not|avoid|stop)(?: \w+){0,3} (?:rejected|denied|refused|declined)"
    r"|(?:you|they|bank) (?:to )?(?:approve|accept|say yes)|get a yes|chance next"
)


def asks_the_reason(said: Sequence[Said]) -> tuple[str, ...]:
    """Pergunta por que saiu aquela decisão, ou o que a mudaria."""
    whole = " . ".join(clause.text for clause in said)
    if _CARD_USE.search(whole):
        return ()
    decided, cause = _DECIDED.search(whole), _CAUSE.search(whole)
    if decided and cause and not _DELAY.search(whole):
        return cause.group(), decided.group()
    asks = any(clause.asks for clause in said)
    if asks and (condition := _IF.search(whole)) and not _ASKS_TO_ASK.search(whole):
        if change := _WOULD_CHANGE.search(whole[condition.end() :]):
            return condition.group(), change.group()
    if (todo := _WHAT_TO_DO.search(whole)) and (goal := _NEXT_TIME.search(whole)):
        return todo.group(), goal.group()
    return ()


# ------------------------------------------------------------------ andamento

# O pedido que já foi feito. Quem diz "pedi aumento" não está pedindo de novo.
ALREADY_ASKED = alternatives(
    r"(?:pedi|solicitei|requeri|enviei|mandei|protocolei|abri)(?! (?:desculpa|para (?:voce|voces) (?:nao|parar)))"
    r"|(?:fiz|fez|fizemos|tinha feito|abriu) (?:\w+ ){0,2}?(?:pedido|solicitacao|requerimento)"
    r"|(?:tinha|havia|tenho|foi) (?:pedido|solicitado) (?:um |o |de )?(?:aumento|limite|mais)"
    r"|(?:i|we) (?:\w+ )?(?:asked|requested|applied|submitted|sent|filed)|i (?:\w+ )?(?:put|sent) in"
    r"|i (?:\w+ )?made (?:a |an |the |my |this |that )?(?:\w+ )?(?:request|application)"
    r"|i (?:ask|request|apply)(?: \w+){1,4} (?:since|ago|last|yesterday)"
    r"|(?:my|the|that|your) (?:\w+ ){0,2}?(?:request|application) (?:for|to)"
)
_THE_REQUEST = (
    r"(?:meu|minha|o|a|aquele|aquela|esse|essa|do|da|no|na|my|the|that|this|our|old|previous|last|earlier|two|both)"
    r" (?:\w+ ){0,2}?"
    r"(?:pedidos?|solicitac(?:ao|oes)|requerimento|proposta|analise|requests?|applications?|review|case"
    r"|(?:aumento|increase|raise)(?! d[aeo] (?!meu |limite|credito|cartao)| in | of (?!limit|my|credit)))"
)
_REQUEST_SAID = re.compile(rf"(?<!\w)(?:{_THE_REQUEST})(?!\w)")
# Só faz sentido para algo que está correndo, então vale também sem "?".
_WAITING = alternatives(
    r"respostas?|retorno|novidades?|noticias?|status|andamento|previsao|prazo|em que pe|cade|em analise"
    r"|(?:foi|esta|ja|sera|e) (?:\w+ )?(?:aprovad[oa]|negad[oa]|aceit[oa]|analisad[oa]|avaliad[oa]|recusad[oa]|liberad[oa]|decidid[oa]|vist[oa])"
    r"|ja (?:aprovaram|decidiram|analisaram|avaliaram|viram|liberaram|saiu|baixou|baixaram|aumentou|subiu|caiu|mudou|entrou)"
    r"|saiu|resultado|demor\w+|quanto tempo|ate quando|esperando|aguardando|aguardo|ninguem|ainda nada|e nada|nada ainda|pendente|em aberto"
    r"|como (?:esta|anda|ficou|vai)|(?:o )?que (?:deu|aconteceu)|parad[oa]|chegou|receberam|acompanhar"
    r"|news|updates?|status|progress|hear|heard|answers?|reply|replied|respon(?:se|ded|d)|results?|waiting|wait"
    r"|(?:was|is|been|being|got|get|already|yet) (?:it |they )?(?:approved|decided|processed|reviewed|accepted|looked at|denied|rejected|granted)"
    r"|(?:go|goes|gone|went|going|come|came|make it|pass|passed|get) through|pending|in progress|under review|in review|on hold|stuck"
    r"|how long|taking|happening|happened|how far|(?:get|got|receive|received|see|seen) my|nobody|no one|not send|sent through"
    r"|follow up|following up|track|whatever happened|any word|(?:did|has|have) it|already pass|pass or"
)
# Estas só com pergunta: "já" e "still" cabem em qualquer frase.
_WAITING_IF_ASKED = alternatives(
    r"ja|ainda|quando|onde|aprov\w+|sai|sair|already|yet|still|when|where|open|done|ready|approved|denied"
)
_PROTOCOL = re.compile(
    r"(?<!\w)(protocolo|protocol|case number|reference(?: number)?|ticket)(?: \w+){0,4}? \w*\d{3,}"
)
# Sem nomear o pedido, só vale o que não se diz de outra coisa.
_VERDICT_PENDING = re.compile(
    r"(?<!\w)(?:(?:foi|esta|ja foi|saiu) (aprovad[oa]) ou n(?:ao)?|(aprovaram|liberaram) ou n(?:ao)?"
    r"|(approved) or (?:not|no|denied|rejected)|whether (?:it|they|you) \w+ (?:been |have )?(decided|approved|reviewed)"
    r"|(under review|em analise)(?: \w+){0,2} (?:still|ainda|desde|since)|(?:still|ainda) (?:\w+ )?(under review|em analise))(?!\w)"
)


def asks_the_progress(said: Sequence[Said]) -> tuple[str, ...]:
    """Quer notícia de um pedido que já fez."""
    whole = " . ".join(clause.text for clause in said)
    if match := _PROTOCOL.search(whole) or _VERDICT_PENDING.search(whole):
        return tuple(term for term in match.groups() if term)
    request = ALREADY_ASKED.search(whole) or _REQUEST_SAID.search(whole)
    if request is None:
        return ()
    waiting = _WAITING.search(whole)
    if waiting is None:
        for clause in said:
            if clause.asks and (waiting := _WAITING_IF_ASKED.search(clause.text)):
                break
    return (request.group(), waiting.group()) if waiting else ()
