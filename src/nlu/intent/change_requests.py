"""A mudança citada foi pedida, ou só comentada?

Tem o verbo e o objeto de um pedido quem ordena ("aumenta meu limite") e também quem teme ("se
baixarem meu limite"), opina ("aumento de limite é cilada") ou conta ("o limite aumenta sozinho").
`src.nlu.framing` lê a moldura em volta do verbo; aqui ela é aplicada às pistas de mudança.
"""

import re

from src.nlu import framing, lexicon
from src.nlu.constructions import LIMIT
from src.nlu.intent.evidence import CHANGES_THE_LIMIT
from src.nlu.intent.ownership import MY_LIMIT
from src.nlu.intent.vocabulary import ANY_RAISE, LIMIT_OR_CREDIT, LIMIT_WORD, LOWER, RAISE

# Fala da mudança sem pedir: condição ("se aumentar, eu cancelo"), medo, opinião e o que já foi
# pedido. Não é recusa, então a regra se cala em vez de responder "reject". "Se puder aumentar" e
# "if possible" são só educação e continuam sendo pedidos.
ONLY_TALKS_ABOUT = re.compile(
    r"^(?:(?:e|mas|and|but|so|entao) )?(?:if|unless|before|after|se|caso|antes de|depois de) "
    r"(?!(?:\w+ ){0,3}?(?:possible|can|could|may|possivel|puder\w*|pudess\w+|der|podem?)(?!\w))"
    r"|(?<!\w)(?:(?:scared|afraid|terrified|worried|nervous) (?:of|about|to)|(?:medo|receio|pavor) de"
    r"|(?:last (?:time|week|month|year)|yesterday)(?: \w+){0,2} (?:asked|requested|tried|wanted)"
    r"|(?:denied|refused|rejected|declined|negaram|negou|recusaram|recusou) (?:my|me|meu|o meu|the)"
    r"|(?:was|were) going to|eu ia|imagin[ae]|suppose|supondo|doubt|duvido"
    r"|(?:never|not|nunca|nao) (?:\w+ )?(?:said|told|mentioned|asked|disse|falei|pedi|mencionei)"
    # "Aumento de limite é cilada", "a higher limit is dangerous": opinião, com verbo de ser.
    rf"|(?:aumento (?:de|do) (?:{LIMIT})|(?:mais|maior) (?:{LIMIT})|(?:higher|bigger|more) (?:{LIMIT})|(?:{LIMIT}) (?:maior|increases?|raises?))"
    r" (?:e|sao|is|are|parece|seems?|looks?|traz|means?|makes?|brings?|costuma|virou)(?! (?:o que|what|possible|possivel|necess\w+|needed|required))"
    r"|falando (?:de|em|sobre) (?:aumento|limite)|talking about|(?:sobre|about) (?:aumento|(?:limit )?increases?)"
    # "Você aumenta o de todo mundo", "o limite aumenta sozinho": presente que conta, não pede.
    rf"|(?:{LIMIT}) (?:\w+ )?(?:aumenta|sobe|diminui|abaixa|baixa)"
    r"|(?<!can )(?<!could )(?<!would )(?<!will )(?<!may )(?<!not )(?<!if )(?:you|they|we|banks?|people) (?:(?:always|never|only|just|keep|usually|all|guys) )*"
    r"(?:raise|increase|lower|cut|reduce|decrease)"
    # "Did you raise my limit?" pergunta o que já aconteceu.
    r"|(?<!why )(?:did|have|has|had) (?:you|they|the bank|someone|somebody|anyone|it)"
    # Outra pessoa mexendo no limite é um alerta. "Can someone raise it?" continua sendo pedido.
    r"|(?<!can )(?<!could )(?<!will )(?:someone|somebody|they|he|she|hackers?|scammers?|thief|alguem|eles?|elas?"
    r"|golpistas?|ladrao)(?! (?:pode|podem|poderia|consegue|can|could|say|says)(?!\w))(?: \w+){1,4}? "
    rf"(?:{ANY_RAISE}|{LOWER})"
    r"|(?:call|calls|called|calling|ligaram|ligou|mensagem|ad|email|sms|propaganda|anuncio)(?: \w+){0,2}"
    r" (?:said|saying|offering|asking|dizia|dizendo|falando|oferecendo|pedindo)"
    r"|would (?:only|just)|would be (?:a |an )?(?:\w+ )?(?:disaster|mistake|nightmare|bad|terrible|risky)"
    r"|so (?:me )?(?:faria|ia|iria|vai|pioraria|atrapalharia)"
    r"|seria (?:um |uma )?(?:\w+ )?(?:absurdo|erro|desastre|pesadelo|problema|pessim[oa]|ruim)"
    r")(?!\w)"
)

# Pistas que já trazem quem pede ("can my limit be raised", "want my limit bigger") ou que reclamam
# do tamanho ("meu limite é baixo demais"). As outras dependem do que vem antes.
_BRINGS_ITS_OWN_FRAME = lexicon.alternatives(
    rf"{LIMIT_OR_CREDIT}|can|could|may|would|will|want|need|like|let|quero|queria|gostaria|preciso|possible"
)

_NAMES_THE_CHANGE = lexicon.alternatives(
    r"aumento|elevacao|ampliacao|majoracao|acrescimo|incremento|expansao|subida|aumentada|aumentinho|esticada|reajuste"
    r"|reducao|diminuicao|corte|rebaixamento|mais|maior|menor|menos|folga|margem|espaco|folego|um|uns|umas"
    r"|enhancement|extension|expansion|reduction|downgrade|more|extra|additional|higher|bigger|larger|greater|smaller|less|bit|little|lot|touch|a"
)

# O limite que se quer, dito com o nome na frente: "limit increase", "limite maior".
_LIMIT_INCREASE = re.compile(
    rf"(?:{LIMIT_OR_CREDIT}) (?:(?:um pouco|bem|muito|que seja) )?(?:increase|raise|enhancement|upgrade|extension|reduction|decrease|cut|downgrade"
    r"|maior(?:zinho)?|mais alto|melhor|menor|mais baixo)"
)


def is_asked_for(clause: str, match: re.Match[str]) -> bool:
    """A mudança que a pista achou está na forma de um pedido?"""
    before, after = clause[: match.start()], clause[match.end() :]
    if framing.says_it_wants(before) or (framing.asks_anyone(before) and MY_LIMIT.search(clause)):
        return True
    first = match.group(1)
    if _LIMIT_INCREASE.match(match.group()) or _NAMES_THE_CHANGE.match(first):
        return framing.is_a_fragment(before, after)
    if _BRINGS_ITS_OWN_FRAME.match(first):
        return True
    if framing.could_be_the_subject(match.group()):
        return framing.is_a_fragment(before, after)
    return framing.opens_the_order(before)


def is_just_talk(intent: str, clause: str, match: re.Match[str], quoted: str) -> bool:
    """O verbo e o objeto estão lá, mas dentro de um relato, de uma condição ou de um conselho."""
    if quoted and match.group() in quoted:
        return True
    frame = framing.only_mentions if intent in CHANGES_THE_LIMIT else framing.is_told_or_supposed
    return frame(clause, match.start())


# "Will you cut my limit if I pay late?" e "podem baixar meu limite sem avisar?" temem o corte. Quem
# o quer diz "can you" ou "please", e está avisado.
FEARS_A_CUT = re.compile(
    r"(?<!\w)(?:will you (?!please)|(?:sem|without) (?:me |eu |my |any )?(?:avis\w+|saber|pedir|autoriz\w+|telling|warning|notice|asking|letting|permission|consent))"
)

# "Vou pedir um aumento pro meu chefe" é o salário.
PAY_RISE = lexicon.alternatives(r"salario|salarial|chefe|patrao|patroa|empresa|firma|salary|boss|work|employer|pay")

# "Aumentar a letra", "aumenta o som": o verbo tem outro objeto.
RAISES_SOMETHING_ELSE = re.compile(
    rf"(?<!\w)(?:{RAISE}) (?:(?:o|a|os|as|esse|essa|meu|minha|um|uma|the|my|this) )+(?!(?:{LIMIT}|credito|credit|valor|cartao|card|meu|minha|um|pouco|bit)(?!\w))\w+"
)

ABOUT_A_CHANGE = lexicon.alternatives(
    rf"{LIMIT}|{ANY_RAISE}|{LOWER}|(?:go|goes|going|went) (?:up|down)|aumento"
    r"|subi(?:u|ram)|aument(?:ou|aram)|baix(?:ou|aram)|ca(?:iu|iram)|rose|risen|dropped|jumped"
)

_MOVES = lexicon.alternatives(
    rf"{ANY_RAISE}|{LOWER}|(?:go|goes|going|went) (?:up|down)"
    # Contado no passado, o que subiu já subiu: "os juros subiram pra 14 por cento".
    r"|subi(?:u|ram)|aument(?:ou|aram)|baix(?:ou|aram)|ca(?:iu|iram)|rose|risen|dropped|jumped"
)


def something_else_moves(clause: str) -> bool:
    """ "O aluguel vai subir pra 1800": o verbo tem outro sujeito, e o valor é dele."""
    move = _MOVES.search(clause)
    if move is None or LIMIT_WORD.search(clause) is not None:
        return False
    before = clause[: move.start()]
    return not (framing.says_it_wants(before) or framing.opens_the_order(before))
