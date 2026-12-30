"""O que a palavra do assunto não decide sozinha: consulta, motivo, andamento e mais três.

"Limite" aparece em pedido de aumento, em reclamação, em conversa com o atendente e em
comentário. Quando a palavra solta decidia, tudo isso virava consulta de limite. Aqui o
assunto só conta com uma construção em volta dele:

- **consulta**: um verbo de ver ou saber, ou uma pergunta de valor, na mesma oração;
- **motivo**: o que o banco decidiu E uma palavra de causa, em qualquer lugar da mensagem;
- **andamento**: um pedido que já foi feito E uma palavra de espera ou de resultado;
- **fraude**: um dinheiro que se moveu E alguém que diz não ter sido ele;
- **dados pessoais**: o que o banco guarda E a vontade de ver, levar ou apagar;
- **perfil**: uma novidade na renda ou no trabalho E o pedido de atualizar.

Da segunda em diante olham a mensagem inteira, porque as pessoas separam os dois lados: "denied.
no explanation, nothing" e "pedi aumento faz dias, cadê a resposta?". Exigir os dois lados é o
que deixa a regra se calar quando só há um: "meu primo foi recusado" não pergunta nada.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass

from src.nlu import framing
from src.nlu.lexicon import alternatives


@dataclass(frozen=True)
class Said:
    """Uma oração, e se ela pergunta."""

    text: str
    asks: bool
    # Tem "?", inclusive em pedido educado: "would you have approved it?" não é um pedido.
    marked: bool = False
    # Fala do limite de outra pessoa ou recusa o assunto: não consulta nada.
    ignored: bool = False


LIMIT = r"limites?|limits?"
SCORE = (
    r"e?scores?|pontuacao|pontos de credito|(?:credit|my|meu) rating|credit (?:points|standing)"
    r"|nota de credito|quantos pontos|how many points|my credit (?:looking|doing|any good|good|bad|ok|okay|healthy|health)"
)
# O placar também se chama score.
_GAME_SCORE = alternatives(r"scores? (?:of|in|for|from) (?:the |last |that )?(?:\w+ )?(?:game|match|final)|(?:game|match|final) score")
_NOT_A_CARD_CREDIT = r"imobiliario|pessoal|consignado|rural|estudantil|rotativo"
# O que mostra a tela de limite: o total, o que sobra e quanto dá para gastar.
_BALANCE = rf"{LIMIT}|credito(?! (?:{_NOT_A_CARD_CREDIT}))|credit(?! cards?| scores?| rating| standing| points| looking| doing| any| good| bad| ok| health)|credit line|saldo|balance(?! sheet)|disponivel"

# Limite que não é o do cartão: o de velocidade, o de idade, o de caracteres, o de uma conta alheia.
OTHER_LIMIT = alternatives(
    r"(?:speed|age|time|weight|word|character|size|data|baggage|luggage|alcohol) limits?"
    r"|limites? (?:de |da |do )?(?:velocidade|idade|tempo|peso|caracteres|bagagem|alcool|dados)"
    r"|(?:no|without|off|sem|city) limits?|limite (?:da (?:minha )?|do )(?:paciencia|razao|possivel)|sky is the limit"
    r"|limites? de (?:memoria|armazenamento|pontos|pessoas|vagas|palavras|tamanho)|limits? (?:of|on|for|to) (?:the )?(?:number of )?(?:characters?|words|people|patience|storage|memory|file size|my patience)"
)

# ------------------------------------------------------------------ consulta

_SEE = (
    # "Olha, meu limite já resolvi": sem o "me", dizer e passar são só conversa.
    r"ver|veja|olhar|consultar|consulta|consulte|mostrar|mostra|mostre|checar|checa|verificar|verifica|verifique"
    r"|conferir|confere|informar|informa|informe|me (?:diz|diga|fala|fale|passa|passe|lembra|lembre|manda|mande|da|de)"
    r"|(?:dizer|falar|lembrar) (?:qual|quanto)|puxar|puxa|puxe|acessar|visualizar|descobrir"
    r"|see(?! (?:the point|why|no))|show|check|view|(?:tell|remind|give|send) me|look up|look at|find out|pull up|verify|display"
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
_OWN = (
    r"meu|meus|minha|my|mine|our|nosso|tenho|temos|i have|i got|we have|have i|me resta|me sobra"
    r"|(?:o|do|the) (?=limit)|(?:i|we) still have|ainda ha|left|resta|sobra"
)
# Mudança no meio da pergunta: ela não é mais sobre quanto é.
_NOT_ABOUT_ITS_VALUE = alternatives(
    r"up with|happen\w*|aconteceu|houve|problem\w*|problema|issue|wrong|errado|request|pedido|application|solicitacao|what if|e se"
)
# "Meu limite dá pra isso?", "is my limit 8,000?": o que se pergunta é o tamanho dele.
_FITS = alternatives(
    r"\d+|enough|suficiente|da|cabe|cobre|cover|covers|fit|fits|still|ainda|left|sobr\w+|resta|restante|e|era|esta|ficou|is|was|through"
    r"|same|igual|mesmo|total|por mes|mensal|monthly|per month|perto|proximo|close|near|over|passei|estour\w+|for|para|volta|renova|reset"
)
_CHANGES = alternatives(
    r"aument\w+|sub(?:ir|iu|a|iram|indo)|baix(?:ar|ou|aram|e|a|ando)|diminu\w+|reduz\w+|cort(?:ar|ou|aram|e)|cancel\w*"
    r"|mud(?:ar|ou|aram|e|a)|liber(?:ar|a|e|am|aram|ou)|aprov\w+|quem|demora\w*"
    r"|rais(?:e|ed|ing)|increas\w+|lower\w*|reduc\w+|decreas\w+|cut|approv\w+|who|changed?|cancel\w*|bump\w*"
)
# "Quando meu limite volta?" pergunta uma data. No meio da frase ("quando abri a conta") não.
_ASKS_WHEN = re.compile(r"(?:(?:e|and|but|mas|so) )?(?:quando|when)(?!\w)")
# Quem já viu, ou vai ver depois, não está pedindo para ver.
_NOT_NOW = re.compile(
    r"(?<!\w)(?:vou|vamos|fui|ia|acabei de|sem|nem|i will|we will|i am going to|i was|i already|i just|i have already|without) (?:\w+ )?$"
)
# "I check my limit every day" conta um hábito; "can I check" e "I want to know" pedem.
_HABIT = re.compile(r"(?<!can )(?<!could )(?<!may )(?<!do )(?<!should )(?<!\w)(?:i|we|they|you) (?:see|check|show|view|verify)(?!\w)")
# "Meu limite subiu?", "did my limit go up?": quem confere uma mudança quer ver o valor.
_CHECKS_A_CHANGE = re.compile(
    rf"(?<!\w)(?:({LIMIT}) (?:\w+ )?(?:ja )?(aumentou|subiu|mudou|baixou|caiu|diminuiu|voltou|went up|went down|changed)"
    rf"|(?:did|has|have) (?:my |the )?({LIMIT}) (?:\w+ )?(go|gone|change|changed|increase|increased|drop|dropped|went))(?!\w)"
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
_QUANTITY = alternatives(r"quanto|qual|how much|what is")
# Quanto cabe no cartão, sem a palavra "limite".
_ROOM_ON_THE_CARD = re.compile(
    r"(?<!\w)(?:(quanto|quanta) (?:\w+ ){0,5}?(gastar|gasto|comprar|usar|disponivel|livre|sobr\w+|rest\w+|falta)"
    r"|(how much|what) (?:\w+ ){0,5}?(spend|charge|put on|use on|left on|available|left over|remaining|to spend)"
    r"|(max|maximum|maximo|teto|ceiling|cap) (?:\w+ ){0,5}?(card|cartao|gastar|spend|charge)"
    r"|(quanto) (?:\w+ ){0,3}?(?:tem|tenho|ha) (?:\w+ ){0,2}?(?:no|nesse|neste) (?:meu )?(cartao)"
    # "Dá pra comprar uma geladeira de 3 mil no cartão?"
    r"|(da para|consigo|posso|cabe|can i|could i|do i have enough) (?:\w+ ){0,3}?(?:comprar|passar|gastar|parcelar|buy|afford|charge|spend|put) (?:\w+ ){1,8}?(cartao|card|credito|credit))(?!\w)"
)
_CARD_NEARBY = alternatives(
    r"cartao|card|credito|credit|limite?|gastar|spend|charge|comprar|buy|compras|purchases?|shopping"
)
_OTHER_ACCOUNT = alternatives(
    r"pix|transfer\w*|saque|sacar|withdraw\w*|boletos?|bill|fatura|loan|emprestimo|divida|debt|owe"
    r"|devo|conta corrente|savings|poupanca"
)


def _looks_up(patterns: Sequence[re.Pattern[str]], clause: str) -> tuple[str, ...]:
    for pattern in patterns:
        match = pattern.search(clause)
        if match and not _NOT_NOW.search(clause[: match.start()]) and not _HABIT.search(clause):
            return tuple(term for term in match.groups() if term)
    return ()


def asks_the_limit(said: Sequence[Said]) -> tuple[str, ...]:
    """As palavras que mostram uma consulta de limite, ou nada."""
    for clause in said:
        if clause.ignored or OTHER_LIMIT.search(clause.text) or _OTHER_ACCOUNT.search(clause.text):
            continue
        if framing.doubts_wanting(clause.text):
            continue
        subject = _LIMIT_SAID.search(clause.text)
        if subject:
            change = _CHECKS_A_CHANGE.search(clause.text)
            if change and (clause.asks or _LOOKUP_VERB.search(clause.text[: change.start()])):
                return tuple(term for term in change.groups() if term)
            if not _CHANGES.search(clause.text) and not _ASKS_WHEN.match(clause.text):
                if terms := _looks_up(_LIMIT_LOOKUPS, clause.text):
                    return terms
                # "Meu limite dá pra isso?", "do I have enough limit?"
                able = _ABILITY.search(clause.text[: subject.start()])
                off = _NOT_ABOUT_ITS_VALUE.search(clause.text)
                fits = _FITS.search(clause.text)
                if clause.asks and fits and not able and not off and (owned := _OWNED.search(clause.text)):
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
        if subject is None or clause.ignored or _GAME_SCORE.search(clause.text):
            continue
        if clause.asks:
            return (subject.group(),)
        if terms := _looks_up(_SCORE_LOOKUPS, clause.text):
            return terms
        if wish := _WANTS_THE_SCORE.search(clause.text):
            return wish.groups()
    whole = " . ".join(clause.text for clause in said)
    subject, cause = _SCORE_SAID.search(whole), _CAUSE.search(whole)
    if subject and cause and not _GAME_SCORE.search(whole):
        return subject.group(), cause.group()
    return ()


def the_question_is_the_score(said: Sequence[Said]) -> bool:
    """A oração que pergunta é a do score, mesmo que cite o limite."""
    return any(clause.asks and not clause.ignored and _SCORE_SAID.search(clause.text) for clause in said)


# "Quero minha pontuação" pede para ver; "quero um score melhor" pede outra coisa.
_WANTS_THE_SCORE = re.compile(
    rf"(?<!\w)(quero|queria|preciso|want|need|give me|share|send|manda|me da)(?: (?:e|o|a|do|da|meu|minha|my|the|current|credit|of|ver)){{0,4}} ({SCORE})(?!\w)"
)


def asks_the_value_apart(said: Sequence[Said], *, score: bool) -> tuple[str, ...]:
    """ "Baixaram meu limite? quanto tá agora", "o score vai até mil, né? o meu tá em quanto"."""
    subject = _SCORE_SAID if score else _LIMIT_SAID
    named = next((match for clause in said if (match := subject.search(clause.text))), None)
    if named is None:
        return ()
    for clause in said:
        if subject.search(clause.text):
            continue
        amount = _QUANTITY.search(clause.text)
        if _BARE_VALUE_QUESTION.fullmatch(clause.text) and (clause.asks or amount):
            return clause.text, named.group()
        if clause.asks and _MINE.search(clause.text):
            return _MINE.search(clause.text).group(), named.group()  # type: ignore[union-attr]
    return ()


_ONLY_FRAMES_THE_SUBJECT = frozenset(
    """
    o a os as um uma de do da meu meus minha minhas my the our your nosso no na em on of for
    atual atuais current total available disponivel hoje today now agora ver view check consultar
    consulta see show saber quero want please por favor cartao card credito credit e and ai entao
    oi ola hi hello bom boa dia tarde noite obrigado thanks atualizado atualizada updated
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
    r"por que|(?:e|mas|foi|so|entao|o) porque|pq|por qual|motivos?|razao|razoes|criterios?|logica|justificativa|justifica|justifique"
    r"|com base em|baseado em|baseou|basearam|por causa|por conta d[eoa]|causa|causou|culpa|explica\w*|explique\w*"
    r"|(?:quero|queria|preciso|gostaria de|consigo|para|me ajuda a|nao) (?:entender|entendi|entendo)|pesou|pesaram|contou|influenciou|atrapalhou|faltou|faltava|impediu"
    r"|o que (?:houve|aconteceu|deu errado|foi que|levou|fez|tem de errado)|qual (?:foi |era |e )?o problema|como assim"
    r"|(?:so|just|is it|was it) because|because (?:i|my|of)|porque (?:eu )?(?:sou|estou|tenho|ganho|nao tenho)"
    r"|why|how come|reasons?|reasoning|explain|explanation|(?:to|not|me|can|really) understand|criteria|criterion|logic|rationale"
    r"|on what|based on|basis|grounds|because of|due to|was it (?:the|my|because)|is it (?:the|my|because)"
    r"|what (?:is |was |went |did i do )?(?:the )?(?:wrong|problem|issue|matter|happened|counted|made you|caused|led|stopped)"
    r"|held against|fault|killed|cost me|to blame|weighed|factors?"
)
# A compra recusada na loja é assunto do cartão, não da análise de limite.
_CARD_USE = alternatives(
    r"compras?|purchases?|(?<!late )(?<!missed )payments?|pagamentos?(?! atrasad)|transac\w+|transactions?|maquininha|na loja|at the (?:store|shop|till|checkout)"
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
    r"|(?:voces|voce|o banco) (?:\w+ )?(?:aprovam|aprova|liberam|libera|aceitam|aceita)|(?:will|do) you (?:approve|accept|say yes)"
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


# "Como vocês chegaram nesse valor?", "why only 2,000?": o critério, sem dizer que foi negado.
_HOW_DECIDED = re.compile(
    r"(?<!\w)(?:(como|how)(?: \w+){0,3}? (decidi\w+|decid(?:e|ed|em)|cheg(?:ou|aram|am) (?:n?ess[ea]|n?est[ea]|a)|avali\w+|definir\w*|definem"
    r"|determined?|come to|came to|come up with|came up with|arrived? at|work(?:ed)? out|reach(?:ed)?)(?! (?:my |the |o |meu )?e?score)"
    r"|(por que|pq)(?: \w+){0,4}? (so|apenas|somente|tao pouco|nao mais|menos|metade)|(why)(?: \w+){0,4}? (only|just|so little|so low|not more|less|half)|(?:^|\. )(?:\w+ )?(why no|por que nao|pq nao)(?= \.|$)"
    r"|(counts? against|counted against|held against|contou contra|pesou contra)|(?:what|which)(?: \w+){1,5}? was the (problem|issue|reason)"
    r"|(what would (?:have to|need to|it take|you need)|o que (?:teria|precisaria|tem) (?:que|de) mudar)"
    r"|(qual (?:foi |e |seria )?(?:o |a )?(?:motivo|razao|criterio|justificativa)|quais (?:sao )?(?:os )?(?:motivos|criterios)|what (?:is|was) the reason|on what grounds|for what reason)"
    r"|(o que (?:me |te |ainda )?(?:impede|impediu|falta|faltou|atrapalha|atrapalhou|segura|pesou)|what (?:is|was) (?:stopping|holding|keeping|preventing|missing)|what held)"
    r"|(what did i do wrong|what went wrong|(?:o que )?(?:eu )?(?:foi que )?(?:eu )?(?:fiz|faco) de errado|onde (?:foi que )?(?:eu )?errei|o que deu errado)"
    # Compara com quem conseguiu: "how come my friend got more than me?"
    r"|(why|how come|por que|pq|como)(?: \w+){0,8}? (got more|gets more|has more|have more|got a bigger|ganhou mais|tem mais|conseguiu)"
    # Arrisca o motivo: "is it because I'm self-employed?", "foi por causa da minha renda?"
    r"|(is it|was it|is this|was this|is that) (?:just |only |really )?(because|due to|my|the \w+ (?:that|payment))"
    r"|(?:foi|e|seria|sera que (?:e|foi)) (?:so )?(por causa|porque|por conta|por eu|por ser)"
    r"|(quem|who|what)(?: \w+){0,2}? (decidiu|decide|decided|decides)"
    r"|(nao concordo|discordo|disagree|contestar|recorrer|appeal|dispute|nao faz sentido|makes no sense|injust[oa]|unfair)(?: \w+){0,5}? (decisao|decision|resultado|outcome|limite|limit|negativa|recusa|denial|refusal|rejection)"
    r"|(baseado em que|com base em que|based on what|what (?:did|do) you base)|(dizer|explicar|falar|say|tell me|explain) (?:o )?(por que|why)(?= \.|$)"
    r"|(maquina|robo|algoritmo|computador|sistema|machine|robot|algorithm|computer|system) (?:que |that )?(decid\w+|decide\w*))(?!\w)"
)


# "Negaram porque eu era autônomo" já traz a resposta. Estas só contam em pergunta.
_WEAK_CAUSE = alternatives(
    r"(?!o )(?:\w+ )?(?:porque|because)(?: \w+)*|culpa|fault|causa|causou|killed|impediu|pesou|contou"
)
# "Foi meu score que barrou?", "was it the late payment that killed my request?"
_BLAMES = re.compile(
    r"(?<!\w)(?:(?:foi|e|sera que foi|seria) (?:o |a |os |as )?(?:meus?|minhas?|esse|essa|isso|o|a) (?:\w+ ){0,4}?que (barr\w+|atrapalh\w+|pes\w+|derrub\w+|impedi\w+|neg\w+|fez|fizeram|recus\w+)"
    r"|(?:was|is) (?:it )?(?:the|my|this|that) (?:\w+ ){1,6}?(?:that |which )?(killed|cost me|blocked|stopped|hurt|caused|ruined|made you|made them|got me|counted against))(?!\w)"
)


def asks_the_reason(said: Sequence[Said]) -> tuple[str, ...]:
    """Pergunta por que saiu aquela decisão, ou o que a mudaria."""
    whole = " . ".join(clause.text for clause in said)
    if _CARD_USE.search(whole):
        return ()
    asks = any(clause.asks or clause.marked for clause in said)
    decided, cause = _DECIDED.search(whole), _CAUSE.search(whole)
    if decided and cause and not _DELAY.search(whole):
        if asks or not _WEAK_CAUSE.fullmatch(cause.group()):
            return cause.group(), decided.group()
    if blame := _BLAMES.search(whole):
        return tuple(term for term in blame.groups() if term)
    if (match := _HOW_DECIDED.search(whole)) and not _DELAY.search(whole) and not _SCORE_SAID.search(whole):
        return tuple(term for term in match.groups() if term)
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
    r"|(?:increase|change|raise|aumento|limite|limit|valor) (?:that )?i (?:asked for|requested|applied for)|(?:sobre|about) (?:o |the )?(?:meu |my )?(?:aumento|increase)"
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
# Perguntar qualquer coisa do próprio pedido é querer saber dele. "Aumento" fica de fora: também
# é o do salário.
_MY_REQUEST = alternatives(
    r"(?:meu|minha|o|a|aquele|aquela|esse|essa|my|the|that) (?:\w+ ){0,2}?(?:pedido|solicitacao|requerimento|analise|request|application)"
)
# Mudar, refazer ou abrir outro pedido não é perguntar do que está correndo.
_NEW_REQUEST = alternatives(
    r"how (?:do|can|to)|como (?:faco|fazer|eu faco)|posso|can i|could i|may i|outr[oa]|another|new|novo|nova|refaz\w*|redo|updat\w+|atualiz\w+|mudar|change|if|se"
)
_SALARY_RAISE = alternatives(r"salario|salarial|trabalho|emprego|chefe|empresa|firma|salary|pay|job|work|boss|company|wage")
# Só faz sentido para algo que está correndo, então vale também sem "?".
_WAITING = alternatives(
    r"respostas?|retorno|novidades?|noticias?|status|andamento|previsao|prazo|em que pe|cade|em analise"
    r"|(?:foi|esta|ja|sera|e) (?:\w+ )?(?:aprovad[oa]|negad[oa]|aceit[oa]|analisad[oa]|avaliad[oa]|recusad[oa]|liberad[oa]|decidid[oa]|vist[oa])"
    r"|ja (?:aprovaram|decidiram|analisaram|avaliaram|viram|liberaram|saiu|baixou|baixaram|aumentou|subiu|caiu|mudou|entrou)"
    r"|saiu|resultado|demor\w+|quanto tempo|ate quando|esperando|aguardando|aguardo|ninguem|ainda nada|e nada|nada ainda|pendente|em aberto"
    r"|ate (?:agora|hoje)(?: \w+){0,2} nada|nothing (?:yet|so far)|no reply|nao recebi|nao tive"
    r"|como (?:esta|anda|ficou|vai)|(?:o )?que (?:deu|aconteceu)|parad[oa]|chegou|receberam|acompanhar"
    r"|(?:ja )?(?:resolveram|responderam|olharam|deu certo|andou|foi para frente)|looking at|looked at|happen|get anywhere"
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
    r"(?<!\w)(?:(protocolo|protocol|case number|reference(?: number)?)(?: \w+){0,4}?|(ticket)(?: number)?) \w*\d{3,}"
)
# Sem nomear o pedido, só vale o que não se diz de outra coisa.
_VERDICT_PENDING = re.compile(
    r"(?<!\w)(?:(?:foi|esta|ja foi|saiu) (aprovad[oa]) ou n(?:ao)?|(aprovaram|liberaram) ou n(?:ao)?"
    r"|(approved) or (?:not|no|denied|rejected)|whether (?:it|they|you) \w+ (?:been |have )?(decided|approved|reviewed)"
    # "Já foi aprovado?", "did it go through?", "vocês já decidiram?"
    r"|(?:^|\. )(?:(?:e|and|so|entao|oi|hi|hello) )*(was i|am i|have i been|fui|eu fui) (?:approved|accepted|denied|aprovad[oa]|aceit[oa]|recusad[oa])"
    r"|(?:^|\. )(?:cade|where is) (?:a |minha |my |the )?(resposta|answer|response|decisao|decision)|(quanto tempo mais|how much longer|ainda nao me (?:responderam|disseram|falaram|retornaram))"
    r"|(desisti d[eoa]|withdraw|cancel\w*|retirar) (?:\w+ )?(?:minha |meu |my |the )?(pedido|solicitacao|request|application)"
    r"|(when (?:it|they|you) (?:is |are |have |has )?(?:decided|decide)|quantos dias (?:faltam|demora)|did you (?:get|receive) (?:it|my))"
    r"|(?:^|\. )(?:(?:e|and|so|entao|mas|but|oi|hi|hello|ai|voces|ta|esta) )*(?:ja (?:foi |esta |esta sendo |saiu |tem |voces )?|foi |has it (?:already )?(?:been )?|was it |is it (?:already )?|did it (?:already )?|have you (?:already )?|did you (?:guys )?|voces ja )"
    r"(aprovad[oa]|analisad[oa]|avaliad[oa]|decidid[oa]|decidiram|aprovaram|analisaram|liberaram|resposta|approved|decided|decide|processed|reviewed|done|go through|gone through|went through|pass|passed)"
    r"|(quanto tempo|quando|ate quando|em quantos dias|how long|when|how many days)(?: \w+){0,6} (respostas?|resultado|analise|avaliacao|aprovacao|aprovam|decisao|retorno|decidem|answers?|response|reply|result|decision|review|approval|hear back|decide)"
    r"|(?:still|ainda) (?:\w+ )?(waiting|esperando|aguardando|pending|pendente)|(waiting|esperando|aguardando) (?:\w+ ){0,3}?(?:answer|response|reply|decision|resposta|retorno|decisao|resultado|analise|review|increase|aumento)"
    r"|(?:^|\. )(?:(?:e|and|so|entao|oi|hi|hello|tem|teve|is there|do you have|got|have you) )*(?:any|alguma?|some|more) (news|updates?|word|novidades?|noticias?|retorno|resposta|answer)(?: (?:yet|ai|already|for me|para mim|pra mim|ja|hoje|today|so far))*(?= \.|$)"
    r"|(under review|em analise)(?: \w+){0,2} (?:still|ainda|desde|since)|(?:still|ainda) (?:\w+ )?(under review|em analise))(?!\w)"
)


def asks_the_progress(said: Sequence[Said]) -> tuple[str, ...]:
    """Quer notícia de um pedido que já fez."""
    whole = " . ".join(clause.text for clause in said)
    if match := _PROTOCOL.search(whole) or _VERDICT_PENDING.search(whole):
        return tuple(term for term in match.groups() if term)
    if _SALARY_RAISE.search(whole):
        return ()
    for clause in said:
        asks_it = clause.asks and not clause.ignored and not _NEW_REQUEST.search(clause.text)
        if asks_it and (mine := _MY_REQUEST.search(clause.text)):
            return (mine.group(),)
    request = ALREADY_ASKED.search(whole) or _REQUEST_SAID.search(whole)
    if request is None:
        return ()
    waiting = _WAITING.search(whole)
    if waiting is None:
        for clause in said:
            if clause.asks and (waiting := _WAITING_IF_ASKED.search(clause.text)):
                break
    return (request.group(), waiting.group()) if waiting else ()


# ------------------------------------------------------------------ fraude

_MONEY_MOVED = alternatives(
    r"compras?|cobrancas?|cobrad[oa]|lancamentos?|debitos?|transferencias?|pix|saques?|gastos?|transac(?:ao|oes)|parcelas?|emprestimos?"
    r"|assinaturas?|codigos?|subscriptions?|codes?|otps?"
    r"|purchases?|charges?|charged|transactions?|payments?|transfers?|withdrawals?|debits?|orders?|loan"
)
_NOT_ME = alternatives(
    r"nao (?:fui|foi) eu|nao foi (?:feit[oa] por mim|minha|meu)|(?:eu )?nao (?:fiz|reconheco|autorizei|comprei|realizei|gastei|contratei|assinei|solicitei|pedi)"
    r"|nunca (?:fiz|vi|ouvi|contratei|assinei|pedi|comprei|estive|fui|pisei|autorizei|usei)|nao (?:e|era|sao) (?:minhas?|meus?)"
    r"|desconhec\w+|sem eu (?:saber|autorizar|fazer|pedir)|sem (?:a )?minha (?:autorizacao|permissao)|nao sei (?:de onde|quem|do que)"
    r"|(?:was|is|were|are) not (?:me|mine|by me|made by me)|not by me|never (?:heard|seen|been|authori[sz]ed|bought|ordered)"
    r"|(?:did not|do not) (?:ask|request|sign up|subscribe|make|authori[sz]e|recogni[sz]e|buy|order|remember|do)|without my (?:permission|knowledge|consent)"
    r"|(?:do not|not) (?:know|recall)(?: (?:about|of|it|this|that|what it is|on my card))?|no idea (?:what|who|where)|unauthori[sz]ed|fraudulent"
)
# A mensagem que se diz do banco e pede um clique, um dado ou pressa.
_BANK_WROTE = alternatives(
    r"me (?:ligaram|ligou|mandaram|mandou|chamaram)|(?:ligaram|ligou|recebi|mandaram|chegou|veio)(?: \w+){0,6} (?:sms|mensagem|email|e mail|whatsapp|link|ligacao|banco|gerente|atendente)"
    r"|(?:got|received|there is|have|sent me)(?: \w+){0,4} (?:text|sms|email|e mail|message|call|whatsapp|link)|(?:called|texted|emailed|messaged) me"
)
_LURE = alternatives(
    r"clic\w+|click\w*|link|confirmar (?:meus?|minhas?|os|a)|confirm (?:my|the)|codigo|senha|token|instalar|install|qr code|premio|prize|won"
    r"|e verdade|(?:is|was) (?:it|this|that) (?:really )?(?:real|you|legit|true|from you)|foram? voces|e voces mesmo|suspeit\w+|estranh\w+|suspicious|fake|falso"
)
# "Não fui eu" diante de um pedido de limite: alguém está usando a conta.
_IMPOSTOR = alternatives(r"nao (?:fui|sou|foi) eu|(?:is|was|were) not me|not by me")
_REQUEST_OR_LIMIT = alternatives(rf"{LIMIT}|aumento|pedido|solicitacao|increase|raise|request")
# "Ainda não fiz o pix" adia; não denuncia.
_NOT_DONE_YET = alternatives(r"ainda nao|not yet|have not|antes de|vou fazer")


def disowns_a_transaction(said: Sequence[Said]) -> tuple[str, ...]:
    """ "Tem uma compra de 90 reais num site. Nunca vi essa loja": as duas metades em orações
    diferentes ainda são uma compra que o cliente não fez."""
    whole = " . ".join(clause.text for clause in said)
    if message := _BANK_WROTE.search(whole):
        if lure := _LURE.search(whole):
            return message.group(), lure.group()
    if impostor := _IMPOSTOR.search(whole):
        if asked := _REQUEST_OR_LIMIT.search(whole):
            return asked.group(), impostor.group()
    moved, denied = _MONEY_MOVED.search(whole), _NOT_ME.search(whole)
    if moved and denied and not _NOT_DONE_YET.search(whole):
        return moved.group(), denied.group()
    return ()


# ------------------------------------------------------------------ dados pessoais

_ERASE_OR_EXPORT = (
    r"apag\w+|exclu\w+|delet\w+|remov\w+|elimin\w+|esque(?:ce|ca|cam|cer|cam se)|export\w+|baix(?:ar|o|e)|download\w*"
    r"|sum(?:ir|am|a) com|copia|copiar|copy|wip\w+|eras\w+|purg\w+|forget|get rid of|destroy"
)
_PERSONAL = (
    r"(?:meus|minhas|meu|minha|my)(?: \w+){0,2}? (?:dados(?! (?:financeiros|do cartao|bancarios))|informac\w+|documentos?|historico"
    r"|registros?|cpf|telefone|endereco|email|localizacao|conversas?|fotos?|data|info|informations?|details|records?|documents?"
    r"|history|files?|address|phone|location|conversations?|chats?|messages?)"
    r"|(?:everything|anything|all|tudo|o que|what|quais|que|which)(?: \w+){0,7}? (?:about|on|of|from|sobre|de|com) (?:me|mim|meu nome|my name)"
)
_KEEPS = (
    r"guard\w+|armazen\w+|ficam?|continu\w+|mantem|salv\w+|colet\w+|sabem?|vendem?|vender|compartilh\w+|proteg\w+|repass\w+"
    r"|keep\w*|kept|stor(?:e|es|ed|ing)|hold\w*|collect\w*|sell\w*|share|shares|sharing|protect\w*|safe|secure|access to|acesso a"
)
_ERASES = _near(_ERASE_OR_EXPORT, _PERSONAL, 4)
# "Everything you have on me deleted", "um arquivo com todos os meus dados".
_THEN_ERASED = _near(_PERSONAL, _ERASE_OR_EXPORT, 3)
_COPY_OF_MINE = re.compile(
    r"(?<!\w)(file|list|copy|arquivo|relatorio|lista|copia|send me|give me|me manda|me envia|quero ver|want to see|see|show(?: me)?|view|(?:me )?mostr(?:a|e|ar)|ver)(?: \w+){0,4}? "
    r"((?:meus|minhas|my)(?: (?:personal|own|dados))? ?(?:dados(?! (?:financeiros|do cartao|bancarios))|informacoes|data|information))(?!\w)"
    r"|(?<!\w)(que|quais|what|which) ((?:\w+ )?(?:informac\w+|dados|data|information) (?:minhas?|meus?|of mine))(?!\w)"
)
_KEEPS_SAID = _near(rf"{_KEEPS}|tem|have|has|got|know", _PERSONAL, 3)
_WHAT_ABOUT_ME = re.compile(
    r"(?<!\w)(what|which|que|quais|o que)(?: \w+){0,4}? (?:have|has|keep|store|know|hold|collect|got|tem|guarda\w*|sabe\w*|coleta\w*|armazena\w*)"
    r"(?: \w+){0,3}? ((?:about|on|of|sobre|de) (?:me|mim))(?!\w)"
)
_ERASE_WORD = alternatives(_ERASE_OR_EXPORT)


def asks_about_my_data(said: Sequence[Said]) -> tuple[str, ...]:
    """Ver, levar ou apagar o que o banco guarda, inclusive em duas orações: "vocês ainda têm meu
    telefone? apaguem"."""
    for clause in said:
        for pattern in (_ERASES, _THEN_ERASED, _WHAT_ABOUT_ME, _COPY_OF_MINE):
            if match := pattern.search(clause.text):
                return tuple(term for term in match.groups() if term)
        if clause.asks and (match := _KEEPS_SAID.search(clause.text)):
            return match.groups()
    whole = " . ".join(clause.text for clause in said)
    kept, erased = _KEEPS_SAID.search(whole), _ERASE_WORD.search(whole)
    return (kept.group(1), erased.group()) if kept and erased else ()


# ------------------------------------------------------------------ perfil

_UPDATE = (
    # Sem o passado: "já atualizei minha renda" conta o que foi feito.
    r"atualiz(?:ar|a|o|e|em|ando|acao)|corrig(?:ir|e|em|indo)|corrij\w+|mudar|mude|mudo|muda|alterar|altera|altere|refazer|refaz|refacam|refaca|editar|informar|incluir"
    r"|adicionar|adiciona|add|include|passar|reavaliar|reassess|declarar|avisar|aviso|contar isso|tell you|let you know|updat(?:e|ing)|correct|fix|change|changing|edit|redo|revise|modify|actuali[sz]e|report|declare|retake|re do"
)
_ABOUT_ME = (
    r"rendas?|salario|remuneracao|faturamento|perfil|cadastro|emprego|trabalho|profissao|ocupacao|dependentes?|despesas|dividas"
    r"|questionario|entrevista|avaliacao|income|salary|wages?|earnings|revenue|profile|jobs?|employment|occupation|dependents?"
    r"|expenses|debts|questionnaire|interview|assessment|evaluation|financial (?:details|information|info|data)"
)
_LIFE_EVENT = alternatives(
    r"(?:arrumei|consegui|comecei|troquei|mudei|sai|entrei|perdi|larguei|deixei)(?: \w+){0,3} (?:emprego|trabalho|trampo|firma|empresa|clt|cargo|servico)"
    r"|(?:agora|hoje) (?:eu )?(?:sou|estou|trabalho) (?:como |de |na |no |em )?(?:clt|mei|pj|registrad[oa]|autonom[oa]|concursad[oa]|servidora?|aposentad[oa]|empregad[oa]|trabalhando|freelancer)"
    r"|(?:agora|now) (?:eu |i )?(?:tenho|have)|i no longer|nao (?:pago|tenho|moro) mais|side job|(?:new|better|second|novo|melhor) (?:job|trabalho|emprego)"
    r"|situacao (?:financeira )?mudou|(?:my |financial )?situation (?:has )?changed|(?:salary|income) is now|(?:renda|salario) agora e"
    r"|passei (?:em |n)(?:um |o )?concurso|fui (?:contratad|promovid|demitid|efetivad|registrad)[oa]|virei (?:pj|mei|clt|autonom[oa]|socio|gerente)|aposentei"
    r"|(?:abri|montei) (?:\w+ ){0,2}(?:empresa|negocio|loja|mei)|(?:nasceu|tive) (?:\w+ ){0,2}(?:filh[oa]|bebe)"
    r"|(?:got|started|start|changed|switched|left|quit|lost|found)(?: \w+){0,4} (?:jobs?|work|working|position|business|company)"
    r"|(?:am|was|got|been) (?:now )?(?:retired|hired|promoted|laid off|freelanc\w+|self employed)|retired|freelancer"
    r"|(?:renda|salario|faturamento|income|salary|revenue|pay|wage)(?: \w+){0,4} (?:aumentou|mudou|dobrou|caiu|subiu|diminuiu|doubled|changed|increased|dropped|went)"
    r"|(?:earn|earning|make|making|ganho|ganhando|recebendo) (?:\w+ )?(?:more|less|mais|menos)|(?:had|have) (?:a |another )?(?:baby|kid|child)"
    r"|(?:quitei|terminei de pagar|paid off|finished paying)|no more debts?"
)
_STALE = alternatives(
    r"wrong|outdated|out of date|old|incorrect|errad[oa]s?|antig[oa]s?|desatualizad[oa]s?|velh[oa]s?|consta\w*|on file|still (?:have|has|shows?|says?|down)"
    r"|ainda (?:tem|consta|aparece|mostra)"
)
_UPDATE_NEAR = _near(_UPDATE, _ABOUT_ME, 4)
# "Errei a renda na entrevista": apontar o erro já é pedir a correção.
_WRONG = r"wrong|outdated|out of date|incorrect|mistake|errad[oa]s?|errei|desatualizad[oa]s?|(?:esta|estao|ficou|ficaram) (?:velh|antig)[oa]s?"
_WRONG_NEAR = (_near(_WRONG, _ABOUT_ME, 4), _near(_ABOUT_ME, _WRONG, 4))
_UPDATE_WORD = alternatives(_UPDATE)
_ABOUT_ME_WORD = alternatives(_ABOUT_ME)
# Contato e senha não entram na entrevista: quem muda é outro atendimento.
_CONTACT = alternatives(
    r"enderecos?|telefones?|celular|e ?mail|senha|cep|address|phone|mobile|password|pin"
)


def wants_to_update_the_contact(said: Sequence[Said]) -> tuple[str, ...]:
    """Telefone, endereço e senha mudam em outro atendimento."""
    whole = " . ".join(clause.text for clause in said if not clause.ignored)
    contact, update = _CONTACT.search(whole), _UPDATE_WORD.search(whole)
    return (update.group(), contact.group()) if contact and update else ()


def _is_hearsay(clause: str) -> bool:
    """ "Se eu mudar de emprego", "dizem que é bom atualizar o cadastro"."""
    news = _UPDATE_WORD.search(clause) or _ABOUT_ME_WORD.search(clause)
    return news is not None and framing.is_told_or_supposed(clause, news.start())


def wants_to_update_the_profile(said: Sequence[Said]) -> tuple[str, ...]:
    """Mudar a renda ou o trabalho que o banco tem. Contar a novidade só vale com o pedido junto:
    "perdi o emprego" sozinho pode ser só um desabafo."""
    whole = " . ".join(clause.text for clause in said if not clause.ignored and not _is_hearsay(clause.text))
    if _CONTACT.search(whole):
        return ()
    for pattern in (_UPDATE_NEAR, *_WRONG_NEAR):
        if match := pattern.search(whole):
            return match.groups()
    update = _UPDATE_WORD.search(whole)
    if update is None:
        return ()
    if event := _LIFE_EVENT.search(whole):
        return event.group(), update.group()
    stale, noun = _STALE.search(whole), _ABOUT_ME_WORD.search(whole)
    return (noun.group(), stale.group()) if stale and noun else ()
