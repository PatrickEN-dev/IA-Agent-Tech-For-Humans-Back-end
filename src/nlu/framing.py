"""Quem pede, e se pede agora: a moldura em volta do verbo.

"Aumenta meu limite" tem o verbo e o objeto de um pedido, e "fui aumentar o limite e o app travou",
"meu gerente disse pra eu aumentar o limite" e "o botão de aumentar limite sumiu" também.

A primeira porta é a FORMA do pedido: a ordem abre a oração (`opens_the_order`), ou alguém diz que
quer ou pergunta com educação se dá (`says_it_wants`). São poucas, e cabem em uma lista. As formas de
falar de um aumento sem pedir não acabam nunca, e uma lista delas sempre deixa passar a próxima.

A segunda porta são as molduras que cabem em volta de um pedido bem formado:

- **relato**: outra pessoa ou um anúncio disse ("meu contador recomenda um limite menor");
- **condição e futuro**: "se vocês aumentarem", "um dia eu quero um limite maior";
- **dúvida**: "não sei se quero aumentar", "aumento ou diminuo?";
- **desmentido**: "quem disse que eu quero mais limite?";
- **ironia**: "ah claro, aumenta pra 1 milhão".

Dentro de uma delas a mudança não vale nada: a regra se abstém e alguém pergunta. Só a educação
escapa ("se der, aumenta", "I was wondering if you could raise it").
"""

import re

from src.nlu import lexicon
from src.nlu.lexicon import alternatives
from src.nlu.text import clean, fold

# ------------------------------------------------------------------ a forma do pedido

# Alguém quer, ou pergunta se dá. Pode vir no meio da oração: "meu salário subiu e quero aumentar".
_LEAD_IN = alternatives(
    r"quero|queria|queremos|preciso|precisava|precisamos|necessito|gostaria|gostariamos|desejo|solicito|mereco|pretendo|peco|venho|vim"
    r"|pode|podem|poderia|poderiam|podia|podiam|podemos|(?:se )?(?:puder|puderem|pudesse|pudessem)|se der|(?:ve|veja|ver|olha) se|posso|consegue|conseguem|consigo|conseguiria|daria|da para|tem como|teria como|(?:e|seria) possivel"
    r"|(?:tem|teria|existe|ha) (?:\w+ )?(?:jeito|forma|possibilidade|chance)|como (?:eu )?(?:faco|fazer|posso|consigo)|como|que tal"
    r"|(?:estou|estamos) (?:querendo|precisando|tentando|interessad[oa]|a fim)|a fim de|bora|vamos|aceito|topo|me (?:ve|da|de|arruma|arranja|ajuda|consegue)"
    # "Vocês liberam mais limite?" e "tem aumento de limite pra mim?" perguntam querendo.
    r"|voces (?:liberam|dao|aumentam|oferecem|fazem)|^tem(?: algum)? *$"
    r"|(?:am i|are we) (?:eligible|entitled)|do (?:i|we) qualify"
    r"|por favor|favor|please|kindly"
    r"|(?:i|we) (?:\w+ )?(?:want|wanted to|need|wish|would (?:\w+ )?(?:like|love|appreciate)|deserve|require|request|am requesting|am asking for|prefer|would (?:rather|prefer))"
    # "I was wondering if you could", "if you can". Em "your site says I could" ninguém pergunta.
    r"|(?:if|whether) (?:you|we|i) (?:could|can|might|would)"
    # "You want to cut my limit?" acusa.
    r"|(?<!you )(?<!they )want|need|(?:would|will) like|like to|love to|id like|looking (?:to|for)|trying to|interested in|hoping (?:to|for)|here (?:to|for)|writing (?:to|for)"
    r"|(?:can|could|would|may|might) (?:not )?(?:you|i|we)|will you|(?:is|would) it (?:be )?(?:\w+ )?possible|is there (?:a|any) (?:way|chance)|any (?:way|chance)"
    r"|how (?:do|can|could|would|to|about)|what about|help me|give me|get me|let me (?:have|get)|let us|do you mind|would you mind"
)
# Entre quem quer e o verbo só cabem estas. Um verbo ou um nome no meio ("quero saber quem baixou")
# já é outra frase.
_IN_BETWEEN = frozenset(
    """
    me eu voce voces nos a gente que se de para o os as um uma uns meu minha nosso esse este essa isso ele logo ja agora hoje urgente
    urgentemente tambem so apenas ai aqui mais muito pouco pouquinho bem ter ser ver fazer pedir solicitar conseguir tentar
    dar arrumar arranjar liberar colocar botar deixar ficar com formular rever analisar avaliar considerar banco em no na
    possibilidade gentileza favor pedido solicitacao ate e entao mas por favor sim limite credito cartao valor possivel faco fazendo pedindo novo nova
    to you i we us be have get got make ask asking for request requesting apply applying the my our an this that it is please also just only
    now today urgently again really maybe if so and but then possible possibly kindly some little bit much even at least card
    limit credit account increase raise one bigger higher see do go set put give add bump could can grant
    consider considering review possibility of
    """.split()
)
# Sem ninguém dizendo que quer, a ordem abre a oração: "então aumenta aí". Um "eu" ou "they" na
# frente faz dela uma notícia.
_OPENS_AN_ORDER = frozenset(
    """
    entao e mas ai agora so ja sim ok oi ola bom por favor me o a um uma meu logo olha vai va voce voces hey hi hello yes please just and so then
    now you the my an kindly also tambem no nao not limite limit credito credit cartao card
    amigo amiga moco moca fi rei mano cara sir madam friend mate uns pouco pouquinho mais bit
    bota coloca poe deixa arruma arranja give set put add get make grant
    """.split()
)
# "The increase limit button": com o artigo colado, "increase" é o nome do botão.
_DETERMINERS = frozenset("the my an a um uma meu your this that".split())


def _is_made_of(text: str, words: frozenset[str]) -> bool:
    return all(word in words or word.isdigit() for word in text.split())


def has_a_lead_in(before: str) -> bool:
    return _LEAD_IN.search(before) is not None


def says_it_wants(before: str) -> bool:
    """Alguém diz que quer, e até o verbo não vem outro assunto."""
    ends = [match.end() for match in _LEAD_IN.finditer(before)]
    return bool(ends) and _is_made_of(before[ends[-1] :], _IN_BETWEEN)


_ANYONE = re.compile(r"(?:^| )(?:can|could) (?:anyone|anybody|someone|somebody)(?: (?:here|please|kindly|help))* ?$")


def asks_anyone(before: str) -> bool:
    """ "Can anyone raise my limit?" pede a quem estiver ouvindo. Só com o limite de quem escreve: "can
    anyone get a limit of 5000?" pergunta dos outros."""
    return _ANYONE.search(before) is not None


def opens_the_order(before: str) -> bool:
    return _is_made_of(before, _OPENS_AN_ORDER) and (not before or before.split()[-1] not in _DETERMINERS)


# Sozinho, o nome da mudança pede ("aumento de limite, por favor"). Com um verbo depois, conta: "o
# aumento do limite caiu bem".
_CLOSES_A_FRAGMENT = _OPENS_AN_ORDER | frozenset(
    """
    para de do da no na em nesse neste nisso mim ate hoje urgente possivel reais r rs to for of on in up at today asap needed necessario wanted obrigado obrigada
    thanks mil k thousand uns about cerca around min max minimo maximo required requested
    seria ser otimo bom legal ajudaria agradeco would be great nice good perfect lovely wonderful appreciated help
    """.split()
)


# "Raising limits should be illegal": no infinitivo ou no gerúndio, e sem dizer de quem é o limite, a
# ordem só existe se a oração acabar ali.
_COULD_BE_THE_SUBJECT = re.compile(r"\w+(?:[aei]r|ing)(?!\w)(?!(?: \w+)*? (?:meus?|minhas?|my|our|o|the)(?!\w))")


def could_be_the_subject(order: str) -> bool:
    return _COULD_BE_THE_SUBJECT.match(order) is not None


def is_a_fragment(before: str, after: str) -> bool:
    closes = _CLOSES_A_FRAGMENT | lexicon.dialect().money_in_an_order
    return _is_made_of(before, _OPENS_AN_ORDER) and _is_made_of(after, closes)


# ------------------------------------------------------------------ relato

_REPORTED = alternatives(
    # Sem o "me" da frente, que faz o imperativo: "me diz como aumentar" pede.
    r"(?<=\w )(?<!me )(?:diz|fala|acha|pensa|sugere|recomenda|aconselha|insiste)"
    r"|(?:disse|fal|ach|mand|aconselh|coment|pens)(?:ou|aram|eram|am|ando|endo|ava)|disse|dizem|dizia|diziam|dizendo|suger(?:iu|iram|em|indo)|recomend(?:ou|aram|am|ando)"
    r"|insist(?:iu|iram|em|indo)|quer(?:em)? que eu|pedi(?:u|ram) (?:para|que)|promet(?:eu|eram)|oferec(?:eu|eram|endo)|(?:li|vi|ouvi)(?: \w+){0,3} (?:que|dizer|falar)"
    r"|anuncio|propaganda|noticia"
    r"|(?<!i )(?<!i just )(?:says?|said|saying|told|tells|telling|thinks?|thought|suggest(?:s|ed|ing)|recommend(?:s|ed|ing)"
    r"|advis(?:es|ed|ing)|insist(?:s|ed|ing)|claim(?:s|ed|ing)|promis(?:es|ed)|offer(?:s|ed|ing)|wants? me to|asked me to|asks me to)"
    r"|(?:i|we) (?:\w+ )?(?:read|heard|saw) (?:that|you|about|banks?|people|somewhere)|(?:ad|ads|advert|article)"
)

# ------------------------------------------------------------------ condição e futuro

# "Se puder", "if you could", "se der": a condição é só educação.
_POLITELY = (
    r"(?!(?:\w+ ){0,3}?(?:possible|can|could|may|possivel|puder\w*|pudess\w+|poss\w+|der|podem?|poderia\w*|consig\w+|consegue\w*"
    r"|da para|tem como|teria como|ok|okay|nao for incomodo)(?!\w))"
)
_CONDITION = re.compile(
    # "Vê se aumenta", "I want to know if": quem verifica ou pergunta não está pondo condição.
    r"(?<!\w)(?:(?<!know )(?<!see )(?<!check )(?<!wonder )(?<!wondering )(?<!ask )if|unless|when|whenever|once|until|till|after|before"
    r"|assuming|suppos(?:e|ing)|imagin(?:e|ing)|in case|provided"
    r"|(?<!ver )(?<!ve )(?<!veja )(?<!olha )(?<!saber )(?<!perguntar )(?<!como )se(?! (?:faz|pede|consegue)(?!\w))"
    r"|talvez|quem sabe|maybe|perhaps|possibly|caso|quando|enquanto|(?:depois|antes|ate|assim|logo|desde) (?:que|de)|supondo|supor|imagin(?:a|e|o|ando)|digamos|a menos que|a nao ser) "
    + _POLITELY
)
_SOMEDAY = alternatives(
    r"someday|some day|one day|one of these days|eventually|in the future|next (?:year|month|week|time)|down the road"
    r"|(?:algum|um|qualquer) dia|(?:algum|um|qualquer) (?:hora |dia )?d(?:esses|esses dias|estes)|qualquer (?:hora|dia) dess[ae]s"
    r"|(?:ano|mes|semana) que vem|(?:no |na )?proxim[oa] (?:ano|mes|semana|vez)|futuramente|no futuro|mais para frente"
)

# ------------------------------------------------------------------ dúvida e desmentido

_DOUBTS = alternatives(
    r"(?:nao sei|nao decidi|em duvida|na duvida|indecis[oa])(?: \w+){0,2} (?:se|entre|sobre)|(?:not sure|do not know|undecided|unsure|on the fence|debating)(?: \w+){0,2} (?:if|whether|about|between|which)"
    r"|why would (?:i|anyone)|should (?:i|we)|(?:devo|deveria) (?:querer|pedir|ter)|(?:quem|who) (?:pode|podem|can|could|consegue)"
    r"|(?:eu )?(?:ia|quase|iria)|(?:i )?(?:almost|nearly|was about to|was planning)"
    r"|did i|por acaso eu"
    r"|(?:nobody|no one|who|ninguem|quem) (?:asked|told|said|wants?|mandou|pediu|disse|falou|quer)"
    # "Back in June you set my limit to 2000": o que o banco já pôs.
    r"|(?:voces?|o banco|eles) (?:colocaram|botaram|deixaram|puseram|passaram|deram|colocou|botou|deixou|passou|deu)"
    r"|(?<!can )(?<!could )(?<!would )(?<!will )(?<!not )(?:you|they|the bank) (?:set|put|gave|moved|made|brought|left|kept)"
)
# Um gerúndio ou infinitivo de sujeito abre a oração como uma ordem: "aumentar meu limite foi um erro".
_JUDGES_IT = alternatives(
    r"(?:foi|seria|e|era|was|is|would be|will be) (?:\w+ )?(?:erro|besteira|cilada|burrice|furada|loucura|mistake|stupid|trap|crazy|terrible|error)"
    r"|(?:ia|iria|vai|pode|would|will|could|might|can|does|do) (?:\w+ )?(?:me )?(?:quebrar|prejudicar|atrapalhar|afetar|hurt|harm|ruin|affect|damage|kill)"
    r"|(?:piora|afeta|prejudica|atrapalha|affects?|hurts?|damages?)(?= )"
)

# ------------------------------------------------------------------ ironia

_MOCKS = alternatives(
    r"yeah right|oh sure|as if|in your dreams|good luck|like you (?:would|will|are going to)"
    r"|(?:great|good|nice|genius|brilliant|lovely|excellent|amazing|wonderful|fantastic) (?:job|idea|move|one|thinking|plan|work)|well done|congrat\w*"
    r"|parabens|(?:bela|otima|brilhante|grande|excelente|linda) (?:ideia|jogada|solucao)|(?:belo|otimo|lindo|grande) (?:trabalho|servico)|genial|que ideia"
    r"|ah claro|ate parece|conta outra|como se (?:voces?|o banco)|me engana que eu gosto|vai sonhando"
)

# "Só falta cortarem meu limite", "next thing you know they cut my limit": ainda não aconteceu.
# E a esperança: "tomara que não diminuam meu limite" não recusa uma oferta.
_FEARS = alternatives(
    r"next thing you know|so falta\w*|era so o que faltava|i bet you|aposto que|(?:i )?dream(?:ed|t)|sonhei"
    r"|(?:tomara|oxala|hopefully|(?:i|we) hope|espero que)(?! (?:that )?(?:you|voces?|it is) (?:can|could|possam?|consigam?|possible)(?!\w))"
)

# ------------------------------------------------------------------ os dois lados

_BOTH_WAYS = tuple(
    re.compile(rf"(?<!\w)(?:{first})(?: \w+){{0,4}}? (?:or|ou|and|e|nor|nem|versus|vs|than|que)(?! (?:sim|nao|not)(?!\w))(?: \w+){{0,3}}? (?:{second})(?!\w)")
    for first, second in (
        (rf"{lexicon.RAISE_VERBS}|aumento|subo", rf"{lexicon.LOWER_VERBS}|diminuo|baixo|abaixo|reduzo"),
        (rf"{lexicon.LOWER_VERBS}|diminuo|baixo|abaixo|reduzo", rf"{lexicon.RAISE_VERBS}|aumento|subo"),
    )
)

# "Vi meu limite e quero aumentar": depois da conjunção começa outro pedido, fora da moldura.
_ASKS_AFTER_ALL = re.compile(
    r"(?<!\w)(?:e|mas|entao|and|so|but)(?: (?:eu|i|agora|now|por isso))? (?:quero|queria|preciso|gostaria|want|need|would like|please|por favor|pode|poderia|can you|could you)(?!\w)"
    # Sem "so": em português ele é "só", e "era só pedir aumento" ainda é o relato.
    r"|(?<!\w)(?:entao|por isso|then)(?: (?:please|por favor|eu|i))? $"
)

_QUOTED = re.compile(r"[\"“”«„]([^\"“”«»„]+)[\"“”»]")
_WANTS_THE_QUOTE = alternatives(r"quero|queria|preciso|gostaria|want|need|please|por favor")


def is_told_or_supposed(clause: str, start: int | None = None) -> bool:
    """Outra pessoa disse, ou só vale se algo acontecer. `start` é onde começa o que foi dito."""
    before = clause if start is None else clause[:start]
    if _SOMEDAY.search(clause):
        return True
    for frame in (_REPORTED, _CONDITION):
        found = None
        for found in frame.finditer(before):  # noqa: B007 - interessa a última
            pass
        if found and not _ASKS_AFTER_ALL.search(before[found.start() :]):
            return True
    return False


def only_mentions(clause: str, start: int | None = None) -> bool:
    """A oração fala de mudar o limite sem pedir a mudança, que começa em `start`."""
    return any(frame.search(clause) for frame in (_DOUBTS, _JUDGES_IT)) or is_told_or_supposed(clause, start)


def mocks(whole: str) -> bool:
    """Elogio e concordância que só se dizem a sério quando não há uma ordem logo depois."""
    return _MOCKS.search(whole) is not None


_DOUBTS_WANTING = re.compile(
    r"(?<!\w)(?:nao sei|em duvida|na duvida|not sure|do not know|unsure)(?: \w+){0,2}? (?:se|if|whether) (?:eu |i )?(?:quero|preciso|devo|peco|want|need|should)(?!\w)"
)


def doubts_wanting(clause: str) -> bool:
    """ "Não sei se quero mais limite": o "não sei" não pergunta quanto é o limite."""
    return _DOUBTS_WANTING.search(clause) is not None


def fears(whole: str) -> bool:
    return _FEARS.search(whole) is not None


def wavers(whole: str) -> bool:
    """ "Aumento ou diminuo?": os dois verbos na mesma pergunta não escolhem nenhum."""
    return any(pattern.search(whole) for pattern in _BOTH_WAYS)


def quoted_words(text: str) -> str:
    """O que está entre aspas, já limpo. Quem escreve 'quero "aumentar limite"' cita o botão que
    quer, e aí as aspas não mudam nada."""
    said = " . ".join(clean(match.group(1)) for match in _QUOTED.finditer(text))
    if not said or _WANTS_THE_QUOTE.search(clean(_QUOTED.sub(" ", text))):
        return ""
    return said


# ------------------------------------------------------------------ de quem é

# O que pode vir depois de "limite da": o que não for isto é dono dele ("o limite da Joana").
_NOT_AN_OWNER = (
    r"meus?|minhas?|cartao|cartoes|credito|conta|banco|app|aplicativo|fatura|mes|semana|dia|ano|visa|master\w*|elo|pix|cheque|saque|compra"
    r"|nubank|agil|especial|valor|mesmo|mesma|que|jeito|qual|lado|possivel|paciencia|razao|razoavel|normal|cliente|noss[oa]|serasa|spc"
    # "What score do I need": em inglês o "do" é o auxiliar, e quem vem depois não é dono de nada.
    r"|i|you|we|they|people|banks"
)
_OWNER_PT = re.compile(rf"(?<!\w)(?:limites?|score|cartao) (?:de credito )?d[ao] (?!(?:{_NOT_AN_OWNER})(?!\w))\w+")
_NOT_AN_OWNER_EN = r"it|that|this|what|who|there|here|how|when|where|let|card|account|month|today|week|year|day|bank|one|he|she|limit|income|salary"
_OWNER_EN = re.compile(
    rf"(?<!\w)(?!(?:{_NOT_AN_OWNER_EN})')\w+(?:'s|s') (?:\w+ ){{0,2}}?(?:limits?|scores?|cards?|credit)(?!\w)"
    r"|(?<!\w)(?:limits?|scores?) (?:of|for) (?:someone|somebody|anyone|everyone|people|others)(?!\w)"
    r"|(?<!\w)(?:company|corporate|business) (?:credit )?(?:card|limit)|cartao corporativo"
)


# O limite de outro banco também não é o daqui, mesmo quando é "meu".
_ANOTHER_BANK = alternatives(
    r"(?:n?outros?|n?um outro) bancos?|(?:another|other|old|previous|different) banks?|banco (?:vizinho|antigo|concorrente|ao lado|da frente)|(?:concorrencia|concorrente|competitors?)"
)


def is_about_another_bank(whole: str) -> bool:
    return _ANOTHER_BANK.search(whole) is not None


def names_another_owner(text: str) -> bool:
    """ "O limite da Joana", "raise Peter's limit": um nome próprio não está em lista nenhuma, mas a
    posse aparece na construção."""
    said = fold(text)
    return _OWNER_PT.search(said) is not None or _OWNER_EN.search(said) is not None
