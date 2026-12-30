"""As palavras que mais de um arquivo daqui usa, para cada uma ter um dono só.

São pedaços de padrão ("limite ou crédito", "um valor com cara de limite") e uns poucos padrões
prontos. O que só um arquivo usa mora nele. As palavras que o resto de `src.nlu` também usa ficam em
`src.nlu.lexicon`.
"""

import re

from src.nlu import lexicon
from src.nlu.constructions import LIMIT

LIMIT_OR_CREDIT = (
    rf"{LIMIT}|credito(?! (?:imobiliario|pessoal|consignado|rural|estudantil|rotativo))|credit(?! cards?| scores?| rating)|credit line"
)

LIMIT_WORD = lexicon.alternatives(LIMIT)
CARD = r"cartao|cartoes|cards?"
REQUEST_NOUN = r"pedidos?|solicitacao|analise|requests?|application|proposta"

# Só valores com cara de limite: "me sobe para 6 mil", e não "subir para o 3 andar".
VALUE = r"\d{1,3} \d{3}|\d{3,}|\d+ ?(?:mil|k|thousand|grand)|\d+k|\w+ (?:mil|thousand)|(?:mil|thousand)"

RAISE = lexicon.RAISE_VERBS
LOWER = lexicon.LOWER_VERBS

# "Extend" também se diz de prazo, então só pede com a pista estrita. Recusar e pedir com
# educação valem para ele do mesmo jeito.
ANY_RAISE = rf"{RAISE}|extend|extending"

# "Why would I need a higher limit" e "why lower my limit" duvidam da ideia; não perguntam de decisão
# nenhuma.
JUST_WHY = rf"why(?! (?:(?:would|should|do) i (?:need|want)|{RAISE}|{LOWER})(?!\w))"

# Muito mais larga que a recusa de `refusals`, e por isso só vale para as pistas estritas.
ANY_NEGATION = lexicon.alternatives(
    r"nao|nem|nunca|jamais|sem|ninguem|nobody|no one|para de|pare de|parem de|chega de|evita|evite"
    # "No" sozinho fica de fora: em português é a preposição de "mais folga no cartão".
    r"|not|never|no (?:need|way|more|reason)|without|stop|avoid|quit"
)

WISH = lexicon.alternatives(
    f"{lexicon.WISH_VERBS}|{lexicon.CHANGE_VERBS}|mudar|request|solicito|pedir|give me"
)

PROFILE_STATEMENT = lexicon.alternatives(
    r"ganho|recebo|i earn|i make|minha renda e|my income(?: is)?|my salary(?: is)?"
    r"|(?:meus? |minhas? )(?:gastos?|despesas?|aluguel) (?:e|sao)|eu gasto|i spend"
    r"|my (?:expenses|rent)(?: (?:is|are))?"
)

# Um destes na frase veta `off_topic`: responder "só falo de banco" a quem perdeu o cartão
# no cinema é pior do que mostrar o menu.
BANKING_CONTEXT = lexicon.alternatives(
    r"agencias?|anuidade|assalt\w+|aplicativo|app|atendente|atendimento|bancos?|boletos?|cartao"
    r"|cartoes|cashback|cobrancas?|comprar|comprei|compras?|cpf|debito|depositos?|dinheiro"
    r"|dividas?|emprestimos?|estorno|extratos?|faturas?|financiamento|fraude|furt\w+|gerente|golpe"
    r"|investimentos?|juros|pagamentos?|pagar|paguei|parcelas?|pix|poupanca|roub\w+|sacar|saque"
    r"|seguro|senha|tarifas?|taxas?|transferencias?|transferir"
    r"|accounts?|cards?|banks?|payments?|pay|paid|bills?|loans?|money|fees?|interest|transfers?"
    r"|password|branch|refund|charges?|charged|purchases?|buy|bought|deposits?|withdraw\w*|debts?"
    r"|insurance|fraud|scam|stolen|stole"
)

THANKS = re.compile(f"{lexicon.THANKS_PT}|{lexicon.THANKS_EN}")

PLEASANTRY = re.compile(
    rf"(?:{lexicon.GREETING_PT}|{lexicon.GREETING_EN}|{lexicon.PLEASANTRY})(?: (?:{lexicon.TRAILING_FILLERS}))*"
)

# Até aqui, o que vem junto de um "oi" ou de uma piada ainda é conversa solta.
SMALL_TALK_LENGTH = 6
