"""As palavras. Só dados: quem decide o que fazer com elas são os outros módulos.

Cada idioma tem a sua lista, e as listas nunca se somam. Acrescentar "no" (inglês) à lista
de negações em português virou do avesso 13 de 15 respostas sobre dívida ("tenho sim, no
cartão" -> não), com a acurácia de intenção intacta. Por isso:

- palavras que existem nos dois idiomas (`HOMOGRAPHS`) nunca decidem sozinhas;
- tudo está escrito na forma de `text.clean`: minúsculas, sem acento, sem apóstrofo, sem
  hífen. Um teste garante isso, porque uma frase fora desse formato nunca casaria.
"""

import re
from typing import Literal

# ------------------------------------------------------------------ vínculo

# Fonte única do tipo. O schema da API e o extrator importam daqui.
EmploymentType = Literal[
    "CLT", "FORMAL", "PUBLICO", "AUTONOMO", "MEI", "APOSENTADO", "DESEMPREGADO"
]

# Mesma grafia nos dois idiomas, sentidos diferentes. Servem de guarda para o detector de
# idioma e de lembrete para quem for escrever uma regra nova.
HOMOGRAPHS = frozenset(
    "no a as me do more real time sim show top for come use data total some date late ate era"
    " fate pare".split()
)

# ------------------------------------------------------------------ números por extenso

UNITS = {
    "zero": 0, "um": 1, "uma": 1, "dois": 2, "duas": 2, "tres": 3, "quatro": 4,
    "cinco": 5, "seis": 6, "sete": 7, "oito": 8, "nove": 9,
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
    "eight": 8, "nine": 9,
}  # fmt: skip

TEENS = {
    "dez": 10, "onze": 11, "doze": 12, "treze": 13, "quatorze": 14, "catorze": 14,
    "quinze": 15, "dezesseis": 16, "dezasseis": 16, "dezessete": 17, "dezoito": 18,
    "dezenove": 19,
    "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
    "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19,
}  # fmt: skip

TENS = {
    "vinte": 20, "trinta": 30, "quarenta": 40, "cinquenta": 50, "sessenta": 60,
    "setenta": 70, "oitenta": 80, "noventa": 90,
    "twenty": 20, "thirty": 30, "forty": 40, "fourty": 40, "fifty": 50, "sixty": 60,
    "seventy": 70, "eighty": 80, "ninety": 90,
}  # fmt: skip

# Em português a centena é uma palavra; em inglês é "two" + "hundred".
HUNDREDS = {
    "cem": 100, "cento": 100, "duzentos": 200, "duzentas": 200, "trezentos": 300,
    "trezentas": 300, "quatrocentos": 400, "quatrocentas": 400, "quinhentos": 500,
    "quinhentas": 500, "seiscentos": 600, "seiscentas": 600, "setecentos": 700,
    "setecentas": 700, "oitocentos": 800, "oitocentas": 800, "novecentos": 900,
    "novecentas": 900,
}  # fmt: skip

HUNDRED = frozenset({"hundred"})

MULTIPLIERS = {
    "mil": 1_000, "k": 1_000, "thousand": 1_000, "grand": 1_000,
    "milhao": 1_000_000, "milhoes": 1_000_000, "mi": 1_000_000, "mm": 1_000_000,
    "million": 1_000_000, "millions": 1_000_000,
    "bilhao": 1_000_000_000, "bilhoes": 1_000_000_000, "bi": 1_000_000_000,
    "billion": 1_000_000_000, "bn": 1_000_000_000,
}  # fmt: skip

# Só valem coladas a algarismos ou depois deles: "mi" e "k" soltos não são números.
DIGIT_ONLY_MULTIPLIERS = frozenset({"k", "mi", "mm", "bi", "bn"})

AND_WORDS = frozenset({"e", "and"})
HALF_WORDS = frozenset({"meio", "meia", "half"})
ARTICLES = frozenset({"a", "an"})
# Sozinhas são artigo ("quero um aumento", "the new one"), nunca um valor.
ONE_WORDS = frozenset({"um", "uma", "one"})

# ------------------------------------------------------------------ o que vem depois do número

# "12 mil" é dinheiro, "2 filhos", "34 anos" e "12x" não são.
COUNT_NOUNS = (
    r"anos?|aninhos?|mes|meses|semanas?|dias?|horas?|hrs?|minutos?|min"
    r"|filh[oa]s?|filhinh[oa]s?|crianca|criancas|dependentes?|enteados?|netos?|irmaos?|pessoas?"
    r"|vez|vezes|parcelas?|prestacao|prestacoes|cartao|cartoes|pontos?|empregos?|trabalhos?"
    r"|carros?|gatos?|cachorros?|quartos?|digitos?|tentativas?|pedidos?|vias?"
    r"|km|kg|metros?|graus|opcoes|perguntas?|andar|x"
    r"|years?|yrs?|months?|weeks?|days?|hours?|minutes?|mins?"
    r"|kids?|child|children|sons?|daughters?|dependents?|people|persons?|adults?"
    r"|times|installments?|instalments?|payments?|cards?|points?|jobs?|cats?|dogs?|cars?"
    r"|bedrooms?|digits?|attempts?|requests?|miles|degrees|questions?|options?"
)

# Rótulos cujo número é um identificador. O número pode vir depois de "é", "número", "#".
ID_LABELS = (
    r"protocolo|protocol|ticket|chamado|ramal|extension|ext|agencia|branch|codigo|code|pin"
    r"|matricula|cep|zip|zip code|postcode|postal code|telefone|phone|celular|cell|cellphone"
    r"|mobile|whatsapp|whats|zap|fone|tel|rg|passaporte|passport|cnpj|cpf|pis|nis|final|ending"
    r"|ending in|ending with|last four|last 4|last digits|opcao|option|item|passo|step|pagina"
    r"|page|conta numero|account number|order number|case number|case|pedido numero"
    r"|apartamento|apto|apt|apartment|bloco|quadra|lote|andar|sala|suite|flat|unit|floor"
    r"|house number|casa numero|numero da casa|flight|voo|room"
)

STREET_WORDS = (
    r"rua|avenida|av|alameda|travessa|rodovia|estrada|praca|largo|street|st|avenue|ave|road|rd"
    r"|boulevard|blvd|lane|drive"
)

# "mil desculpas" não é um valor.
IDIOM_AFTER_THOUSAND = (
    r"desculpas?|perdoes|obrigad[oa]s?|gracas|vezes|coisas|maravilhas|beijos|abracos|thanks"
    r"|thank|times|apologies|things"
)

# ------------------------------------------------------------------ moedas

# Do mais específico para o mais genérico: "dolar canadense" precisa ganhar de "dolar".
CURRENCY_NAMES: list[tuple[str, str]] = [
    ("CAD", r"dolar(?:es)? canadenses?|canadian dollars?|cad"),
    ("AUD", r"dolar(?:es)? australianos?|australian dollars?|aussie dollars?|aud"),
    ("USD", r"dolar(?:es)? (?:americanos?|comercial|turismo)|(?:us|american|u s) dollars?"
            r"|dolar(?:es)?|dollars?|bucks|usd"),
    ("EUR", r"euros?|eur"),
    ("GBP", r"libras? esterlinas?|libras?|esterlinas?|pounds? sterling|british pounds?|pounds?"
            r"|sterling|quid|gbp"),
    ("JPY", r"ienes?|yen|yens|japanese yen|jpy"),
    ("ARS", r"pesos? argentinos?|argentin(?:e|ian|a) pesos?|ars"),
    ("MXN", r"pesos? mexicanos?|mexican pesos?|mxn"),
    ("CNY", r"yuan|yuans|renminbi|rmb|cny"),
    ("CHF", r"francos? suicos?|swiss francs?|chf"),
    ("BRL", r"reais|real brasileiro|brazilian reai?s?|brazilian real|brl"),
]  # fmt: skip

CURRENCY_CODES = tuple(code for code, _ in CURRENCY_NAMES)

# Símbolos que nomeiam a moeda. O "$" sozinho fica de fora: quem escreve "$10,000" em um
# app que só opera em reais não disse em que moeda está pensando.
CURRENCY_SYMBOLS: list[tuple[str, str]] = [
    ("BRL", r"r\$"),
    ("USD", r"us\$|u\$s|usd ?\$|u\$"),
    ("CAD", r"c\$|ca\$|cad ?\$"),
    ("AUD", r"a\$|au\$|aud ?\$"),
    ("EUR", r"€"),
    ("GBP", r"£"),
    ("JPY", r"¥"),
]

# Moedas que existem mas não têm cotação aqui. Responder com o dólar americano a quem
# perguntou do neozelandês seria inventar.
UNSUPPORTED_CURRENCIES = (
    r"(?:new zealand|hong kong|singapore|taiwan|jamaican|namibian|kiwi|liberian|fijian)"
    r" dollars?"
    r"|dolar(?:es)? (?:neozeland\w+|de hong kong|de singapura|de cingapura|taiwanes\w*)"
    r"|(?:chilean|colombian|uruguayan|cuban|dominican|philippine) pesos?"
    r"|pesos? (?:chilen\w+|colombian\w+|uruguai\w+|cuban\w+|dominican\w+)"
    r"|egyptian pounds?|libras? egipcias?|pesos?"
    r"|bitcoins?|btc|rupees?|rupias?|rand|won|liras?|guaranis?|coroas?|krone|krona"
)

# "real" é moeda, adjetivo inglês e adjetivo português. Só conta com um vizinho que o
# denuncie: "dólar para real", "o real hoje", "1 real". Nunca em "real time", "for real",
# "tempo real" ou "the real reason".
REAL_BEFORE = (
    r"o|do|em|para|pra|ao|no|contra|versus|vs|um|the|to|in|into|against|per|por|x|dolar|euro"
    r"|libra|iene|peso|dollar|pound|yen|usd|eur|gbp|jpy|and|e|ou|or|cotacao|cambio|moeda"
)
REAL_AFTER = (
    r"hoje|agora|esta|vale|valendo|e|ou|para|pra|em|caiu|subiu|today|now|please|and|or|worth"
    r"|right|against|vs|versus|x|to|in|por|per|contra|brasileiro|tomorrow|dolar|euro|dollar"
    r"|currently|this"
)

# ------------------------------------------------------------------ datas

MONTHS = {
    "janeiro": 1, "fevereiro": 2, "marco": 3, "abril": 4, "maio": 5, "junho": 6,
    "julho": 7, "agosto": 8, "setembro": 9, "outubro": 10, "novembro": 11, "dezembro": 12,
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6, "july": 7,
    "august": 8, "september": 9, "october": 10, "november": 11, "december": 12,
    "jan": 1, "fev": 2, "feb": 2, "mar": 3, "abr": 4, "apr": 4, "mai": 5, "jun": 6,
    "jul": 7, "ago": 8, "aug": 8, "set": 9, "sep": 9, "sept": 9, "out": 10, "oct": 10,
    "nov": 11, "dez": 12, "dec": 12,
}  # fmt: skip

# ------------------------------------------------------------------ vínculo: sinônimos

# Testados nesta ordem: "unemployed" e "self employed" antes de "employed", "funcionário
# público" antes de "funcionário".
EMPLOYMENT_PATTERNS: list[tuple[EmploymentType, str]] = [
    ("DESEMPREGADO",
     r"desempregad[oa]|sem emprego|sem trabalho|sem trampo|procurando emprego|desocupad[oa]"
     r"|nao trabalho|nao estou trabalhando|estou parad[oa]|afastad[oa]|sem renda fixa"
     r"|perdi (?:o|meu) emprego|fui demitid[oa]|dona de casa|do lar"
     r"|unemployed|jobless|out of work|between jobs|no job|not employed|not working"
     r"|do not work|do not have a job|without a job|looking for (?:a job|work)|laid off"
     r"|lost my job|homemaker|housewife|stay at home (?:mom|mum|dad|parent)"),
    ("APOSENTADO",
     r"aposentad[oa]|aposentadoria|aposentei|pensionista|beneficio do inss|recebo do inss"
     r"|retired|retiree|pensioner|on a pension|state pension|my pension"),
    ("PUBLICO",
     r"servidor(?:a)? (?:publico|publica|municipal|estadual|federal)|servidora?|concursad[oa]"
     r"|funcionari[oa] public[oa]|empregad[oa] public[oa]|setor publico|militar"
     r"|(?:no|do|para o|pelo) governo|trabalho (?:no|para o|pelo) (?:estado|municipio)"
     r"|(?:na|da|pela) prefeitura"
     r"|civil servant|public servant|public sector|public employee"
     r"|(?:government|state|federal|municipal|city) (?:employee|worker)"
     r"|for the (?:government|state|city|city hall)|government job"),
    ("AUTONOMO",
     r"autonom[oa]|(?:por|trabalho por|minha) conta propria|conta propria|trabalho por conta"
     r"|freelancer|freela|freelance|freelancing|profissional liberal|prestador(?:a)? de servicos?"
     r"|pj|pessoa juridica|motorista de (?:uber|aplicativo|app)|(?:motorista|dirijo) (?:da|para a)? ?(?:uber|99)"
     r"|entregador(?:a)?|diarista|bicos?"
     r"|self employed|independent contractor|contractor|gig worker|gig work|work for myself"
     r"|(?:uber|lyft|delivery|rideshare) driver|drive for uber"),
    ("MEI",
     r"mei|micro ?empreendedor(?:a)?|empreendedor(?:a)? individual|empreendedor(?:a)?"
     r"|empresari[oa]|pequeno negocio|meu proprio negocio|(?:tenho|dono de|dona de) um negocio"
     r"|(?:business|shop|store) owner|small business|own (?:a|my own|my) (?:business|shop|store|company)"
     r"|entrepreneur"),
    ("FORMAL", r"empresa privada|setor privado|iniciativa privada|private (?:company|sector)"),
    ("CLT",
     r"clt|carteira assinada|registrad[oa]|empregad[oa]|contratad[oa]|assalariad[oa]"
     r"|trabalhador(?:a)? formal|emprego fixo|emprego formal|funcionari[oa]"
     r"|employed|employee|full time|salaried|permanent (?:job|contract|position|employee)"
     r"|on (?:a )?payroll|part time (?:job|employee)|steady job"),
]  # fmt: skip

# Curtas ou ambíguas demais para valer no meio de uma frase ("liberal arts teacher",
# "federal express driver", "perdi minha carteira"), mas claras como resposta inteira.
EMPLOYMENT_WHOLE_ANSWER: dict[str, EmploymentType] = {
    "parado": "DESEMPREGADO", "parada": "DESEMPREGADO", "nada": "DESEMPREGADO",
    "publico": "PUBLICO", "governo": "PUBLICO", "prefeitura": "PUBLICO",
    "federal": "PUBLICO", "estadual": "PUBLICO", "municipal": "PUBLICO",
    "government": "PUBLICO", "public": "PUBLICO",
    "liberal": "AUTONOMO", "independente": "AUTONOMO", "independent": "AUTONOMO",
    "cnpj": "AUTONOMO", "uber": "AUTONOMO", "ifood": "AUTONOMO",
    "formal": "FORMAL", "privado": "FORMAL", "private": "FORMAL",
    "carteira": "CLT", "registro": "CLT", "empresa": "CLT", "inss": "APOSENTADO",
}  # fmt: skip

# "meu marido tá desempregado" fala do marido.
OTHER_PEOPLE = (
    r"marido|esposa|espos[oa]|mulher|namorad[oa]|noiv[oa]|companheir[oa]|mae|pai|pais|irma|irmao"
    r"|sogr[oa]|amig[oa]|avo|tio|tia|prim[oa]|chefe"
    r"|husband|wife|partner|boyfriend|girlfriend|fiance|fiancee|spouse|mother|father|mom|mum|dad"
    r"|parents|brother|sister|friend|roommate|boss"
)

# ------------------------------------------------------------------ dependentes

DEPENDENT_NOUNS = (
    r"filh[oa]s?|filhinh[oa]s?|crianca|criancas|dependentes?|enteados?|menores?"
    r"|kids?|child|children|sons?|daughters?|dependents?|dependants?|stepsons?|stepdaughters?"
)
DEPENDENT_ADJECTIVES = r"pequen[oa]s?|menores|lind[oa]s?|small|young|little|grown|beautiful"

# ------------------------------------------------------------------ compilação


def alternatives(pattern: str) -> re.Pattern[str]:
    """Alternativas do léxico como palavra inteira."""
    return re.compile(rf"(?<!\w)(?:{pattern})(?!\w)")

# ------------------------------------------------------------------ verbos de mudança

# Só formas que pedem (infinitivo, imperativo, gerúndio). O passado ("aumentou",
# "baixou") descreve o que já aconteceu e não pode virar pedido.
RAISE_VERBS = (
    r"aumentar|aumenta|aumente|aumentem|aumentando|subir|sobe|suba|elevar|eleva|eleve|ampliar"
    r"|amplia|amplie|expandir|estender|crescer|acrescentar|liberar|libera|libere"
    r"|increase|increasing|raise|raising|bump|bumping|boost|boosting|expand|expanding|grow|up"
)
LOWER_VERBS = (
    r"diminuir|diminui|diminua|diminuindo|reduzir|reduz|reduza|reduzindo|baixar|baixa|baixe"
    r"|abaixar|abaixa|abaixe|cortar|corta|corte|encolher"
    r"|lower|lowering|reduce|reducing|decrease|decreasing|cut|cutting|drop|shrink|bring down"
)
CHANGE_VERBS = (
    r"mudar|muda|mude|passar|passa|passe|alterar|altera|altere|ajustar|ajusta|ajuste|colocar"
    r"|coloca|coloque|deixar|deixa|deixe|voltar|volta|volte|ir|vamos"
    r"|change|changing|move|set|make|adjust|put|go|take|bring|get"
)
WISH_VERBS = (
    r"quero|queria|preciso|precisava|gostaria|desejo|pode ser|posso ter|me da"
    r"|want|wanted|need|like|love|prefer|have|get"
)
