"""As palavras. Só dados: quem decide o que fazer com elas são os outros módulos.

Cada idioma tem a sua lista, e as listas nunca se somam. Acrescentar "no" (inglês) à lista
de negações em português virou do avesso 13 de 15 respostas sobre dívida ("tenho sim, no
cartão" -> não), com a acurácia de intenção intacta. Por isso:

- palavras que existem nos dois idiomas (`HOMOGRAPHS`) nunca decidem sozinhas;
- tudo está escrito na forma de `text.clean`: minúsculas, sem acento, sem apóstrofo, sem
  hífen. Um teste garante isso, porque uma frase fora desse formato nunca casaria.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from decimal import Decimal

from src.country import CountryCode, get_country
from src.policy.credit_policy import EmploymentCode, EmploymentType

# ------------------------------------------------------------------ vínculo

# Mesma grafia nos dois idiomas, sentidos diferentes. Um teste garante que nenhuma delas
# troca o idioma da conversa, e a lista lembra quem for escrever uma regra nova.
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
    # O inglês da Índia conta em cem mil e em dez milhões: "2 lakhs" virava dois reais.
    "lakh": 100_000, "lakhs": 100_000, "crore": 10_000_000, "crores": 10_000_000,
}  # fmt: skip

# Só valem depois de algarismos: "um bi" e "dois mm" por extenso são outra coisa. "dez k" e
# "dois mi" se dizem.
DIGIT_ONLY_MULTIPLIERS = frozenset({"mm", "bi", "bn"})

# "três vírgula cinco mil", "three point five thousand"
DECIMAL_WORDS = frozenset({"virgula", "ponto", "point"})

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
    r"protocolo|protocol|reference|ref|reference number|confirmation number|ticket|chamado|ramal|extension|ext|agencia|branch|codigo|code|pin"
    r"|matricula|cep|zip|zip code|postcode|postal code|telefone|phone|celular|cell|cellphone"
    r"|mobile|whatsapp|whats|zap|fone|tel|rg|passaporte|passport|cnpj|cpf|pis|nis|final|ending"
    r"|ending in|ending with|ends in|ends with|last four|last 4|last digits|senha|password|passcode|cvv|cvc|token"
    r"|codigo de seguranca|security code|opcao|option|item|passo|step|pagina"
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
            r"|dolar(?:es)?|dollars?|bucks|usd|dolas?"),
    ("EUR", r"euros?|eur"),
    ("GBP", r"libras? esterlinas?|libras?|esterlinas?|pounds? sterling|british pounds?|pounds?"
            r"|sterling|quid|gbp"),
    ("JPY", r"ienes?|yen|yens|japanese yen|jpy"),
    ("ARS", r"pesos? argentinos?|argentin(?:e|ian|a) pesos?|ars"),
    ("MXN", r"pesos? mexicanos?|mexican pesos?|mxn"),
    ("CNY", r"yuan|yuans|renminbi|rmb|cny"),
    ("CHF", r"francos? suicos?|swiss francs?|chf"),
    ("BRL", r"reais|real brasileiro|brazilian reai?s?|brazilian real|brl"
            # Gíria, e só depois de um número: "eu conto com vocês" não é dinheiro.
            r"|(?<=\d )(?:contos?|pilas?)|(?<=mil )(?:contos?|pilas?)"),
]  # fmt: skip

CURRENCY_CODES = tuple(code for code, _ in CURRENCY_NAMES)

# Símbolos que nomeiam a moeda. O "$" sozinho fica de fora: quem escreve "$10,000" em um
# app que só opera em reais não disse em que moeda está pensando.
CURRENCY_SYMBOLS: list[tuple[str, str]] = [
    # "RS$" é um "R$" digitado depressa. Lido como "$", seriam dólares em uma conta americana.
    ("BRL", r"r\$|(?<!\w)rs\$|brl ?\$"),
    ("USD", r"us\$|u\$s|usd ?\$|u\$"),
    ("CAD", r"c\$|ca\$|(?<!\w)can\$|cad ?\$"),
    ("AUD", r"a\$|au\$|aud ?\$"),
    ("EUR", r"€"),
    ("GBP", r"£"),
    ("JPY", r"¥"),
    ("ARS", r"(?<!\w)ar\$|ars ?\$"),
    ("MXN", r"(?<!\w)me?x\$|mxn ?\$"),
]

# Moedas que existem mas não têm cotação aqui. Responder com o dólar americano a quem
# perguntou do neozelandês seria inventar.
UNSUPPORTED_CODES = r"inr|zar|ngn|ghs|kes|aed|ils|sek|nok|dkk|pln|krw|hkd|sgd|nzd|thb"
UNSUPPORTED_CURRENCIES = (
    r"(?:new zealand|hong kong|singapore|taiwan|jamaican|namibian|kiwi|liberian|fijian)"
    r" dollars?"
    r"|dolar(?:es)? (?:neozeland\w+|de hong kong|de singapura|de cingapura|taiwanes\w*)"
    r"|(?:chilean|colombian|uruguayan|cuban|dominican|philippine) pesos?"
    r"|pesos? (?:chilen\w+|colombian\w+|uruguai\w+|cuban\w+|dominican\w+)"
    r"|egyptian pounds?|libras? egipcias?"
    r"|bitcoins?|btc|ethereum|rupees?|rupias?|(?:south african )?rands?|korean won|won coreano|liras?|guaranis?"
    r"|coroas? (?:sueca|norueguesa|dinamarquesa)s?|krone[rn]?|krona|kronor"
    # As que quem escreve inglês mais cita. "Won", "try" e "rub" são palavras, e ficam de fora.
    r"|nairas?|cedis?|shillings?|dirhams?|riyals?|shekels?|baht|ringgits?|zloty|zlotys|forints?|roubles?|rubles?|dinars?|taka"
    rf"|{UNSUPPORTED_CODES}"
    # "peso" sem dizer de onde. O de dois países é atendido e tem nome próprio na lista acima.
    r"|pesos?(?! (?:argentinos?|mexicanos?)(?!\w))"
)
# As formas que não dizem de que país é o peso.
BARE_PESO = frozenset({"peso", "pesos"})
# Um "$" com o país na frente é outro dólar, ou outro peso: "HK$ 7000" não são 7.000 da conta.
UNSUPPORTED_SYMBOLS = r"(?:[₹₿₩₽₺₪฿]|(?<!\w)(?:nz|hk|sg?|nt|col|clp)\$)"

# "real" é moeda, adjetivo inglês e adjetivo português. Só conta com um vizinho que o
# denuncie: "dólar para real", "o real hoje", "1 real". Nunca em "real time", "for real",
# "tempo real" ou "the real reason".
REAL_BEFORE = (
    r"o|do|em|para|pra|ao|no|contra|versus|vs|um|the|to|in|into|against|per|por|x|dolar|euro"
    r"|libra|iene|peso|dollar|pound|yen|usd|eur|gbp|jpy|and|e|ou|or|cotacao|cambio|moeda"
)
REAL_AFTER = (
    r"hoje|agora|esta|vale|valendo|e|ou|para|pra|pro|em|caiu|subiu|today|now|please|and|or|worth"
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
     r"|do not work|do not have a job|without a job|looking for (?:a job|work)"
     r"|(?:(?:was|got|been) )?laid off"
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
     r"|for the (?:government|state|city|city hall|council|nhs)|government job|local council|nhs"
     r"|(?:state|public|government) (?:school|hospital|university)"),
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
     r"|(?:business|shop|store) owner|small business|(?:own|run|have) (?:a|my own|my)(?: (?:small|little|family|online|corner))? (?:business|shop|store|company|cafe|salon|bakery)"
     r"|entrepreneur"),
    ("FORMAL", r"empresa privada|setor privado|iniciativa privada|private (?:company|sector)"),
    ("CLT",
     r"clt|(?:trabalho|emprego) de carteira|carteira assinada|registrad[oa]|empregad[oa]|contratad[oa]|assalariad[oa]"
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

# Quem mais pode depender de alguém. Só conta quando a resposta é uma lista de pessoas.
RELATIVES = (
    r"esposa|mulher|marido|companheir[oa]|conjuge|mae|pai|avo|sogra|sogro|irmao|irma|tia|tio"
    r"|wife|husband|spouse|partner|mother|mom|mum|father|dad|grandmother|grandma|grandfather"
    r"|brother|sister|aunt|uncle"
)
DEPENDENT_NOUNS = (
    r"filh[oa]s?|filhinh[oa]s?|crianca|criancas|dependentes?|enteados?|menores?|idos[oa]s?"
    r"|menin[oa]s?|bebes?|boys?|girls?|bab(?:y|ies)"
    r"|kids?|child|children|sons?|daughters?|dependents?|dependants?|stepsons?|stepdaughters?"
)
DEPENDENT_ADJECTIVES = r"pequen[oa]s?|menores|lind[oa]s?|small|young|little|grown|beautiful"

# ------------------------------------------------------------------ compilação


def alternatives(pattern: str) -> re.Pattern[str]:
    """Alternativas do léxico como palavra inteira."""
    return re.compile(rf"(?<!\w)(?:{pattern})(?!\w)")


# Um padrão que não casa com nada, para a lista que um país não tem.
NEVER = r"(?!)"


# ------------------------------------------------------------------ verbos de mudança

# Só formas que pedem (infinitivo, imperativo, gerúndio). O passado ("aumentou",
# "baixou") descreve o que já aconteceu e não pode virar pedido.
RAISE_VERBS = (
    r"aumentar|aumenta|aumente|aumentem|aumentarem|aumentando|subir|subirem|sobe|suba|elevar|eleva|eleve|ampliar"
    r"|amplia|amplie|expandir|estender|crescer|acrescentar|liberar|libera|libere"
    r"|esticar|estica|estique|dobrar|dobra|dobre|triplicar|triplica|arrochar|arrocha"
    r"|acrescenta|acrescente|incrementar|incrementa|incremente|turbinar|turbina"
    # "Up" não entra: "look up my limit" e "what's up with my limit" não pedem nada.
    r"|increase|increasing|raise|raising|bump|bumping|boost|boosting|expand|expanding|grow"
    r"|double|doubling|triple|stretch|enhance|enhancing|upgrade|upgrading|hike|beef up|top up"
)
LOWER_VERBS = (
    r"diminuir|diminui|diminua|diminuindo|reduzir|reduz|reduza|reduzindo|baixar|baixa|baixe"
    r"|abaixar|abaixa|abaixe|cortar|corta|corte|encolher|abaixem|diminuam|reduzam|rebaixar|enxugar|derrubar"
    r"|lower|lowering|reduce|reducing|decrease|decreasing|cut|cutting|drop|dropping|shrink|bring down"
    r"|slash|trim|halve|downgrade|scale down|dial down|knock down|cut back|scale back|minimi[sz]e"
    r"|(?:bring|knock|take|turn|dial|scale) (?:it|this|that|my limit|the limit) down"
)
CHANGE_VERBS = (
    r"mudar|muda|mude|passar|passa|passe|alterar|altera|altere|ajustar|ajusta|ajuste|colocar"
    r"|coloca|coloque|deixar|deixa|deixe|voltar|volta|volte|ir|vamos"
    r"|botar|bota|bote|poe|ponha|jogar|joga|jogue|puxar|puxa|levar|leva|chegar|chegue|manda|mandar|reach|push|hit"
    r"|change|changing|move|set|make|adjust|put|go|take|bring|get"
)
WISH_VERBS = (
    r"quero|queria|preciso|precisava|gostaria|desejo|pode ser|posso ter|me (?:da|ve|arruma|arranja)"
    # "I have 5k and want 8k": ter não é querer, só "can I have" é.
    r"|want|wanted|need|like|love|prefer|(?:to|can i|could i|may i) have|get"
)

# ------------------------------------------------------------------ controle da conversa

# Cada item é comparado com a oração INTEIRA, nunca procurado dentro dela. É o que impede
# "show me the menu", "my sim card" e "minha esposa falou" de responderem a uma oferta.

YES_PT = (
    # "Sí" é de quem fala espanhol, e o português não tem outra leitura para ela sozinha.
    r"sim|s|ss|si|claro|claro que sim|com certeza|quero|quero sim|gostaria|gostaria sim|aceito"
    r"|pode|pode (?:ser|sim|ir|seguir|continuar|prosseguir|fazer|mandar|mandar ver|confirmar"
    r"|gravar|salvar|aplicar|atualizar|enviar|crer|fechar)"
    r"|pode pa|demorou|fechou|partiu"
    r"|vamos|vamos la|vamos nessa|bora|bora la|manda|manda ver|manda bala"
    r"|confirmo|confirmado|confirma|confirmar|confere|de acordo|concordo|positivo"
    r"|isso|isso mesmo|isso ai|exato|exatamente|correto|certo|certinho|perfeito|otimo"
    r"|tudo certo|esta certo|esta tudo certo|esta correto|combinado|fechado|beleza|boa|show"
    r"|show de bola|top|uhum|aham|por favor|acho que sim|verdade|verdadeiro|tenho sim"
    r"|sim (?:senhor|senhora|eu quero|eu aceito|faz isso|faca isso)|vai em frente|segue|pode seguir em frente|fechou|topo|eu topo|autorizo|eu autorizo"
    r"|infelizmente sim|(?:no momento|agora|por enquanto) sim|e isso mesmo|por mim (?:ok|tudo bem|pode ser)|sem duvida|pode sim|esta bom|fico com esse"
)
YES_EN = (
    r"yes|yeah|yea|yes i do|yes i would|sure|sure thing|of course|certainly|definitely"
    r"|yes i (?:want|accept|agree|confirm)(?: (?:it|that|this|to))?|yes you (?:can|may)|by all means|for sure"
    r"|that is fine(?: (?:with|by) me)?|fine by me|let us go with (?:that|it)|i will take it"
    r"|ok|okay|okey|all right|alright|go ahead|go on|do it|do that|please do|please|let us do it"
    r"|let us do that|let us go|that is right|that is correct|correct|right|exactly"
    r"|confirm|confirmed|i confirm|i do|i would|i would like that|i would love to|i think so"
    r"|looks good|looks right|perfect|great|i accept|i agree|agreed|deal|true|cool|awesome"
    r"|works for me|that works|proceed|please proceed|let us do this"
    r"|(?:yes )?that would be (?:great|lovely|nice|perfect|wonderful|brilliant|fine|ideal)"
    r"|i am in|(?:sure )?why not"
    r"|(?:that )?sounds (?:good|great|fine|perfect)(?: to me)?|absolutely|go for it"
    # Índia, África Ocidental e Reino Unido: "kindly proceed", "do the needful", "yes na", "aye".
    r"|(?:please |kindly )*(?:proceed|go ahead|do so|do the needful)|yes (?:na|o|sha|sir|ma am|madam|boss)"
    r"|aye|yeh|yh|ya|you bet|uh huh|mhm|righto|crack on|go on (?:then|now)"
)
# Concordância frouxa: "ok, cancela" é um cancelamento e "ok, obrigado" é um agradecimento.
SOFT_YES = frozenset(
    "ok okay okey certo beleza boa show top otimo perfeito great perfect right alright cool"
    " awesome".split()
) | {"all right"}

NO_PT = (
    r"nao|(?:quero|preciso|precisa|vou querer|pode) nao|nao quero|nao quero (?:nao|isso|agora|nada)|nao quero isso (?:agora|nao)|nao precisa"
    r"|nao precisa nao|nao preciso|nao vou querer|nao gostaria|nao obrigad[oa]|nao pode"
    r"|(?:(?:eu |era |foi |estou )?(?:so |de )?)?brincadeira|(?:estou |estava )?(?:so )?brincando"
    r"|(?:ah )?(?:entao )?deixa(?: assim)?(?: entao)?"
    r"|agora nao|hoje nao|no momento nao|nao agora|ainda nao|por enquanto nao|melhor nao|prefiro nao"
    r"|acho que nao|claro que nao|com certeza nao|nao foi (?:isso|o) que eu (?:disse|pedi|falei)|depois|mais tarde|talvez depois|talvez mais tarde"
    r"|deixa para depois|outra hora|nunca|jamais|negativo|dispenso|nem|nem pensar"
    r"|de jeito nenhum|nada|nao nada|(?:eu )?(?:ja )?(?:disse|falei) (?:que )?nao"
    r"|melhor nao(?: \w+){1,3}|melhor deixar(?: (?:como esta|assim|quieto|para la))?|deixa (?:assim|como esta)|deixe como esta|prefiro deixar(?: (?:como esta|assim))?|nao (?:vai|vou) (?:rolar|fazer isso)"
    r"|declino(?: d[ao] (?:oferta|proposta))?|recuso(?: a (?:oferta|proposta))?"
    r"|nao (?:me interessa|me convem|estou interessad[oa]|tenho interesse)|sem interesse"
    r"|errado|esta errado|isso esta errado|esta tudo errado|incorreto|nao esta certo"
    r"|nao e isso|nao confere|nao confirmo|tem um erro|tem erro|que errado"
)
NO_EN = (
    r"no|nope|nah|no way|no need|no thanks|no thank you|not now|not yet|not today|not really"
    r"|(?:i am |i was )?(?:just |only )?(?:kidding|joking)|jk"
    r"|let us not|leave it(?: (?:for now|there))?|forget the whole thing|do not bother"
    r"|i will leave it(?: (?:for now|there))?|not this time|no can do"
    r"|not interested|maybe later|later|another time|some other time|never|negative|false"
    r"|(?:nah|nope|no) (?:i am |you are |your )?(?:good|fine|all right|alright)"
    r"|i (?:already )?said no|i decline|not for me|i am not interested"
    r"|i do not|no i do not|i do not want (?:it|to|that|this)|i would rather not(?: \w+){0,3}"
    r"|i do not think so|please do not|do not|skip it|i (?:would )?prefer not to|i am (?:good|fine)"
    r"|(?:that is )?not what i (?:said|meant|want|wanted|asked)(?: for)?|i am all set"
    r"|(?:absolutely|definitely|certainly|of course) not"
    r"|i will pass(?: (?:for now|on that|on this|on it|this time))?"
    r"|that is wrong|that is not right|that is not correct|that is incorrect|this is wrong"
    r"|it is wrong|wrong|incorrect|not right|not correct|there is a mistake|there is an error"
)

CANCEL_PT = (
    r"cancelar|cancela|cancele|cancela (?:tudo|isso|ai)|quero cancelar|pode cancelar"
    r"|desistir|desisto|desisti|quero desistir|deixa para la|deixa quieto|deixa isso para la"
    r"|esquece|esqueca|esquece isso|quero voltar|voltar?(?: (?:ao|para o) (?:menu|inicio|comeco))?"
    r"|menu|parar|para|pare|quero parar|chega"
    r"|nao quero mais|nao quero continuar|mudei de ideia|me arrependi"
)
CANCEL_EN = (
    r"cancel|cancel (?:it|that|this|everything)|i want to cancel|stop|stop it|i want to stop"
    r"|quit|exit|abort|never mind|forget it|forget that|forget about it|go back|back"
    r"|i want to go back|back to (?:the )?menu|main menu|the menu|i changed my mind"
    r"|i regret (?:it|that)"
)

GOODBYE_PT = (
    r"tchau|tchau tchau|xau|adeus|ate logo|ate mais|ate a proxima|ate amanha|ate breve"
    # Depois do "tchau" vem uma pessoa. "Tchau não, espera" ficou, e "tchau dinheiro" reclama.
    r"|(?:tchau|ate logo|ate mais) (?!(?:nao|dinheiro|salario|limite|saldo)(?!\w))\w+|flw|falou|sair|quero sair|pode sair"
    r"|(?:pode |quero |vamos )?(?:encerrar|finalizar|terminar)"
    r"(?: (?:o |a |este |esse |essa |esta )?(?:atendimento|conversa|chat|sessao|papo))?"
    r"|(?:e |era )?so isso|e so isso por hoje|(?:e |era )isso|(?:isso )?e tudo|por hoje e so|nada mais"
    r"|nao preciso (?:de )?mais nada|nao preciso mais|estou (?:indo|saindo)"
    r"|(?:preciso|tenho que) ir(?: embora)?|ja vou|vou nessa|falamos depois|a gente se fala"
    r"|fico por aqui|vou ficando por aqui|vou desligar|vou sair|pode fechar(?: (?:o chat|a conversa|aqui))?|volto (?:depois|mais tarde|amanha|outro dia|outra hora)"
    r"|(?:ate|te vejo) (?:segunda|terca|quarta|quinta|sexta|sabado|domingo|semana que vem|mais ver)|bom descanso|bom (?:fim de semana|trabalho|dia para (?:voce|voces))|boa semana"
    r"|(?:isso )?(?:era|e) tudo(?: (?:por hoje|que eu (?:queria|precisava)))?|(?:era |e )?so (?:isso )?(?:por hoje|que eu (?:queria|precisava))"
    r"|fui|vou indo|inte|ate (?:um )?(?:outro|outra|otro|otra) (?:dia|hora)|ate (?:depois|a vista)"
    r"|(?:fica|fique|fiquem|vai|va) (?:com|cum) deus|(?:passar|passe|passem) bem"
    r"|dou por encerrad[oa](?: \w+){0,4}|(?:um )?(?:abraco|abracos|beijo|beijos|bjs|bjo|abs)"
)
GOODBYE_EN = (
    r"bye|bye bye|goodbye|good bye|bye (?!(?:not|money|cash|salary|limit|savings)(?!\w))\w+|see you|see ya|see you (?:later|soon|tomorrow|around)"
    r"|take care|good night|i am done|we are done|that is all|that is it"
    r"|that (?:will|would) be (?:all|it|everything)(?: from me| for (?:now|today)| i needed)?"
    r"|(?:i )?(?:have to|got to|need to) (?:run|go)|i am off(?: now)?|signing off|farewell|cheerio"
    r"|(?:bye|goodbye) (?:and |for )?(?:take care|now)|so long|ta ta|have to (?:leave|head out)|i (?:must|should) (?:go|be going|get going)"
    r"|(?:that is|it is|this is) (?:all|it|everything)(?: (?:for (?:now|today)|from me|i (?:needed|wanted|need)))*"
    r"|(?:i have |i )?got (?:everything|all|what) i (?:needed|need|wanted)|no (?:more|further) questions|we are finished(?: here)?"
    r"|i (?:will|am going to) (?:be back|come back|go now|leave now|head out)(?: (?:later|tomorrow|soon|another time))?"
    r"|you can close (?:this|the chat|it)|until (?:next time|tomorrow|later)|enjoy your (?:day|evening|weekend)|i am (?:leaving|going|heading off)(?: now)?"
    r"|(?:talk|speak) to you (?:later|soon|tomorrow)|catch you later"
    r"|that is everything(?: i needed)?|that is all i needed|i am leaving(?: now)?|i have to go"
    r"|talk soon"
    r"|nothing else|log out|log me out|sign out|sign me out"
    r"|(?:end|close|finish) (?:the |this )?(?:chat|conversation|session)"
    r"|have a (?:good|nice|great) (?:one|day|evening|night|weekend)"
)

# "Trabalho como atendente" responde qual é o emprego; não pede para falar com um.
HUMAN_IS_MY_JOB = (
    r"(?:sou|era|fui|trabalho|trabalhei|trabalhava|emprego|vaga|ser|virar|virei|promovid[oa]|profissao)(?: \w+){0,3} (?:atendente|gerente|supervisor(?:a)?|representante|funcionari[oa]|operador(?:a)?|consultor(?:a)?)"
    r"|(?:o|a|um|uma) atendente d[aeo] (?!banco|voces|verdade)\w+"
    r"|(?<!um )(?<!uma )(?<!o )(?<!a )(?<!com )atendente (?:de|em|na|no|numa|num) (?:\w+)"
    r"|(?:i am|i was|i work|work as|job as|being|become)(?: (?:an?|the|as|in|for|\w+ing)){0,3}"
    r"(?: \w+)? (?:agent|representative|customer (?:service|support|care)|operator|manager|supervisor|employee|attendant)"
)

# Procurado dentro da oração: quem pede uma pessoa raramente usa só uma palavra.
HUMAN_REQUEST_PT = (
    r"atendente|atendimento humano|central de atendimento"
    r"|(?:falar|conversar|fala|resolver|tratar) com (?:um |uma |o |a |algum |alguma |seu )?"
    r"(?:pessoa|humano|alguem|gerente|ser humano|gente|representante|supervisor|responsavel"
    r"|funcionari[oa]|consultor(?:a)?)"
    # "Me transfere pro gerente", "chama um humano": o verbo de passar a conversa adiante.
    r"|(?:chama|chame|chamar|transfere|transfira|transferir|passa|passe|encaminha|encaminhe|me bota"
    r"|me coloca|me liga|me conecta) (?:me )?(?:(?:para|com|ai|logo|um|uma|o|a|seu|algum|alguma) ){0,3}"
    r"(?:humano|ser humano|gerente|representante|supervisor|responsavel|pessoa|alguem|gente)"
    # "Alguém que me ajude", "uma pessoa que entenda": o que se pede é gente, não um cargo.
    r"|(?:preciso|quero|queria|tem|cade|existe|algum|gostaria)(?: \w+){0,3} (?:alguem|pessoa|gente|humano|funcionari[oa]) (?:que|para|de verdade|real|do banco)"
    r"|(?:ligar|falar|telefonar) (?:para|com) (?:voces|a central|o banco|o sac|o suporte|a ouvidoria|a equipe)|ouvidoria|call center"
    # Quatro algarismos ao lado, e só quatro, são a outra metade de um Customer ID: "AG-0800-6405".
    r"|(?<!\d{4} )0800(?! \d{4}(?!\w))"
    r"|(?:qual|tem|algum|me (?:da|passa|manda)|cade)(?: \w+){0,2} (?:telefone|whatsapp|numero)(?: \w+){0,2} (?:de voces|do banco|do sac|do suporte|para falar|para ligar|contato)"
    r"|(?:suporte|atendimento|atendente) (?:humano|por telefone|presencial|com gente|com pessoa)|(?:humano|pessoa) de verdade"
    r"|(?:telefone|numero) (?:para|de) (?:contato|ligar|falar)|ligar para (?:voces|voce|o banco|a central)"
    r"|(?:tem|existe|algum|alguma)(?: \w+){0,2} (?:funcionari[oa]|responsavel|humano|pessoa)"
    r"|entrar em contato com (?:um |uma |o |a )?(?:pessoa|atendente|gerente|banco|voces|alguem)"
    r"|(?:pessoa|humano|alguem|gente) (?:para |que )?(?:me atender|me atenda|falar comigo)"
    r"|me (?:liga|ligue|ligar|ligam) alguem|alguem (?:me ligar|me liga|pode me ligar)"
    r"|(?:reclamar|resolver(?: isso)?|tratar(?: disso)?) com (?:um |uma |o |a |seu )?(?:gerente|supervisor|responsavel)"
    r"|alguem do banco (?:pode )?me (?:ligar|liga)"
    r"|(?:alguem|gente|alguma pessoa|uma pessoa) de (?:carne e osso|verdade) (?:ai|aqui|nesse|neste|para|no chat)"
    r"|telefone (?:do|da) (?:atendimento|central|suporte)"
    r"|me (?:transfere|transfira|passa) para (?:um |uma )?(?:pessoa|humano|alguem)"
)
HUMAN_REQUEST_EN = (
    r"(?:speak|speaking|talk|talking|chat|chatting|deal|dealing|word|connect me|connect us|transfer me|put me through|pass me|hand me over)"
    r" (?:over )?(?:to|with) (?:(?:an?|the|your|some|one|any|of|real|live|actual|proper) ){0,4}"
    r"(?:human|person|people|agent|representative|rep|someone|somebody|anyone|staff|officer"
    r"|attendant|attendent|supervisor|manager|advisor|adviser|operator|employee|member of staff)"
    r"|(?:want|need|like|is there|are there|get|can|prefer|rather)(?: \w+){0,3} (?:someone|somebody|anyone|a person|a human|real person|actual person|actual human|real human|human being)"
    r"(?: (?:who|that|to(?! (?:review|check|look|reconsider|decide|approve))|from|at|in|on|instead|here|there|please|real))"
    r"|(?:call|ring|phone) (?:you|the bank|you guys|someone|somebody)(?: (?:directly|instead|on the phone))?|call cent(?:er|re)|hotline|helpline|help desk"
    r"|(?:is there|do you have|what is|have you got|give me|got)(?: \w+){0,2} (?:phone|telephone|contact|support|customer) (?:number|line)|over the phone|(?:por|pelo) telefone"
    r"|number (?:that )?(?:i|we) can (?:call|ring|dial|phone)"
    r"|(?:human|live|real) (?:support|help|assistance|being|chat)|speak to a manager|escalate"
    r"|(?:get|give|bring|call|find) me (?:(?:an?|the|your|some|real|live) ){0,3}"
    r"(?:human|manager|supervisor|representative|agent|operator|person)"
    r"|(?:human|person|someone|somebody)(?: \w+){0,1} (?:help|assist|call|phone|ring|contact) me|human (?:help|assistance|being)"
    r"|on the (?:phone|line) with (?:an? |the |your )?\w+|(?:number|line)(?: \w+){0,2} (?:do|can|should) i (?:call|ring|dial)"
    r"|(?:phone|telephone|contact|helpline) (?:number )?(?:\w+ ){0,2}(?:somebody|someone|to call|i can call"
    r"|to ring|to reach you)"
    r"|(?:can|could|have) (?:somebody|someone)(?: from (?:the )?\w+)? (?:call|ring|phone|contact) me"
    r"|(?:human|live|real) (?:agent|support|person please|operator|representative)"
    r"|(?:want|need|get me|give me) (?:a |an )?(?:real|live|actual) (?:person|human)"
    r"|customer (?:service|support|care)|(?:call|phone|contact|reach) (?:the )?support"
    r"|(?:person|human|someone|somebody|anyone) (?:i can |to |for me to )(?:talk|speak)(?: to| with)?"
)
# Uma pessoa do banco e um verbo de pedir, em qualquer ordem: "cadê o gerente", "assign me an
# agent", "quero ser atendida por uma pessoa". Sozinha, a pessoa só é assunto.
STAFF = (
    r"humano|ser humano|atendente|gerente|supervisor(?:a)?|representante|funcionari[oa]s?|responsavel|operador(?:a)?|consultor(?:a)?|ouvidoria"
    r"|(?:pessoa|gente)(?: (?:real|de verdade|de carne e osso))?|alguem d[aeo] (?:\w+)"
    r"|human|humans|agent|manager|supervisor|representative|rep|attendant|attendent|operator|employee|staff|advisor|adviser|colleague|real person|actual person"
    r"|person in charge|support team|(?:someone|somebody|anyone) (?:from|at|in|who works)(?: \w+)?"
)
ASKS_FOR_STAFF = (
    r"falar|conversar|escrever|reclamar|resolver|atendid[oa]|atender|atenda|atende|chama\w*|chame|transfer\w+|encaminh\w+|contato|contatar|contactar|cade|bota|bote|coloca|coloque|ligar|liga|ligue|liguem"
    r"|speak|talk|write to|served|helped|attended|chat|assign|connect|transfer|forward|redirect|contact|reach|escalate|see|get me|give me|put me|pass me|call|calling|in touch"
)
# Quem pede para ser chamado quer alguém do outro lado.
CALL_ME = (
    r"me (?:liga|ligue|ligam|liguem|telefona|telefone|retorna|retorne|retornem)|liga(?:r)? (?:de volta )?para mim|quero uma ligacao"
    r"|(?:call|ring|phone) me(?: back)?(?= (?:please|now|on|at|today|tomorrow|when|asap)|$)|give me a (?:call|ring)|call me back"
)
# Cansar de falar com a máquina é pedir uma pessoa, mesmo com "não quero" na frente.
TIRED_OF_THE_MACHINE = (
    r"(?:cans\w+|chega|farto|farta|odeio|detesto|para|pare|parar|nao (?:quero|aguento|adianta|gosto|suporto)(?: \w+)?)"
    r"(?: \w+){0,5} (?:com|para) (?:um |uma |o |a |essa |esse |uns )?(?:robos?|maquinas?|bots?|computador(?:es)?)"
    r"|(?:tired|sick|done|fed up|enough|stop|hate|not|rather not|no more)(?: \w+){0,6} (?:to|with) (?:an? |this |the |some )?"
    r"(?:machines?|robots?|bots?|computers?|ai|chatbots?)"
)
# "Uma pessoa" sozinha não está aqui: é a resposta de quem tem um dependente.
HUMAN_WHOLE = (
    r"(?:um )?humano|(?:a )?human|(?:an )?agent|operator|representative|gerente|manager|supervisor"
    r"|me transfere"
    r"|(?:eu )?(?:quero|queria|preciso de) (?:um |uma |o )?(?:humano|pessoa|pessoa real"
    r"|pessoa de verdade|ser humano|gerente)"
    r"|(?:i want|i need|i would like|get me|give me) (?:a |an |the )?"
    r"(?:human|human being|person|real person|real human|agent|manager|representative)"
    r"|nao quero falar com (?:um |uma )?(?:robo|maquina|bot)"
    r"|i do not want to talk to (?:a )?(?:bot|robot|machine)"
)

REPEAT_PT = (
    r"(?:eu )?(?:nao entendi|nao entendi (?:nada|direito|a pergunta|isso)|nao compreendi)|como assim"
    r"|(?:voce )?(?:pode|poderia|consegue|da para)? ?(?:repetir|repete|repita|explicar|explica"
    r"|explique|esclarecer|reformular|falar de novo|dizer de novo)"
    r"(?: (?:melhor|mais devagar|com calma|mais simples|de outro jeito|de novo|isso|a pergunta))*"
    r"|(?:fala|fale|pode falar) mais devagar|de novo|hein|o que|que"
)
REPEAT_EN = (
    r"what|pardon|pardon me|excuse me|sorry|come again|i do not understand"
    r"|i did not (?:understand|get that|get it)"
    r"|(?:can|could) you (?:please )?(?:repeat|explain|rephrase|clarify)(?: (?:that|it|the question|again))*"
    r"|(?:please )?(?:repeat|say that again|say it again|rephrase)(?: (?:that|it|the question|please))*"
    r"|what do you mean|again"
)

THANKS_PT = (
    r"(?:(?:ok|beleza|certo|show|otimo|perfeito) )?(?:muito |mt )?"
    r"(?:obrigad[oa]|obrigadao|brigadao|gracias|valeu|agradeco|agradecid[oa]|grat[oa])"
    r"(?: (?:mesmo|demais|viu|por tudo|pela ajuda|pela atencao|pelas informacoes|por ajudar|pela forca))*"
    r"|(?:voce |vc )?(?:me )?ajudou (?:muito|bastante|demais)"
    # Bênção é agradecimento em boa parte do país.
    r"|deus (?:te |lhe |os |vos )?(?:abencoe|pague)(?: \w+){0,3}"
)
THANKS_EN = (
    r"(?:(?:ok|okay|many|great|perfect|cool|awesome|alright) )?(?:thanks|thank you|ty|i appreciate it|i appreciate that)"
    r"(?: (?:a lot|so much|very much|a million|again|for (?:your|the|all your) (?:help|time|support)"
    r"|for everything|for helping))*"
    r"|cheers(?: mate)?|much appreciated|(?:that (?:was|is) )?(?:really |very |so |super )?helpful"
    r"|god bless(?: you)?"
    r"|you (?:have been|are|were) (?:a |of |such a )?(?:great |big |huge |real )?help"
    r"|i am (?:very |so |really )?(?:grateful|thankful)(?: for (?:the|your) (?:help|support))?"
)

GREETING_PT = (
    r"(?:eae|e ai|eai|fala|salve)(?: ai)? (?:mano|cara|parceiro|galera)|eae|salve|o de casa"
    r"|oi|oii+|ola|oie|opa|alo|e ai|eai|bom dia|boa tarde|boa noite|tudo bem|tudo bom|como vai"
    r"|(?:oi|ola|e ai|opa) (?:tudo bem|tudo bom|bom dia|boa tarde|boa noite|gente|pessoal)"
    r"|(?:(?:oi|ola|opa|e ai|bom dia|boa tarde|boa noite) )?(?:tudo|td|esta tudo) (?:bem|bom|certo|joia|tranquilo|beleza|em ordem|em paz)(?: (?:com|por) \w+| ai| contigo)?"
    r"|(?:(?:oi|ola|opa|e ai|bom dia|boa tarde|boa noite) )?como (?:vai|vao|esta|estao|voce esta|voces estao)(?: (?:voce|voces|as coisas|a vida|o dia|por ai|hoje))?"
    r"|(?:(?:oi|ola|opa|bom dia|boa tarde|boa noite) )?(?:tem )?(?:alguem|gente) (?:ai|por ai|em casa|online)|prazer(?: em conhecer)?|quanto tempo"
    r"|(?:oi|ola|opa|bom dia|boa tarde|boa noite) (?:a todos|para todos|para (?:voce|voces)|meu amigo|minha amiga|banco|assistente|amigos?|querid[oa]|moc[oa])"
)
GREETING_EN = (
    r"hi|hii+|hiya|heya|yo|hello|hey|morning|evening|afternoon|(?:morning|evening|afternoon) (?:all|everyone|mate|folks)"
    r"|(?:you )?(?:alright|all right)(?: (?:mate|there|love|pal))|hi there|hello there|hey there|good (?:morning|afternoon|evening|day)"
    r"|how are you|how are you doing|how is it going|what is up|howdy|greetings"
    r"|(?:hi|hello|hey) (?:good morning|good afternoon|good evening|everyone|bank)"
    r"|(?:(?:hi|hello|hey|yo|good (?:morning|afternoon|evening|day)) )?how (?:are|is|have) (?:you|things|it|everything|everyone|your day|life)(?: (?:been|going|doing|today|this morning|all))*"
    r"|(?:(?:hi|hello|hey|yo) )?(?:is )?(?:anybody|anyone|someone) (?:home|there|here|around)|are you there|nice to meet you|good to (?:see|meet) you"
    r"|(?:hope|trust) (?:you are|all is|everything is) (?:well|good|fine|ok)|long time no see|sup|wassup|what is (?:good|new)"
    r"|(?:hi|hello|hey|good (?:morning|afternoon|evening|day)) (?:to you|all|again|sir|madam|team|friend|my friend|assistant|dear|folks|guys|mate|buddy)(?: (?:all|too|sir|or madam))?"
)

# O que acompanha um "oi" sem dizer ainda o assunto. O menu é a resposta certa para todas.
PLEASANTRY = (
    r"(?:beleza|suave|firmeza|joia|tranquilo|certo|de boa|td bem|gente|pessoal|fala ai|fala|blz)(?: (?:ai|com voce|por ai))?"
    r"|(?:voce |voces )?(?:pode|podem|poderia|consegue|teria como|da para)(?: por favor)? me (?:ajudar|dar uma ajuda|atender)(?: (?:aqui|hoje|por favor|com uma coisa|com algo|numa coisa))*"
    r"|(?:eu )?(?:preciso|precisava|queria|quero|gostaria) (?:de )?(?:uma |sua |um pouco de )?(?:ajuda|ajudinha|informacao|uma informacao)(?: (?:aqui|por favor|sua|de voces))*|me ajuda(?: (?:aqui|por favor|ai))*"
    r"|(?:can|could|would) (?:you|anyone|someone) (?:please )?help(?: me)?(?: (?:out|please|with something|today))*"
    r"|i (?:need|want|would like|could use) (?:some |a little |your |a bit of )?(?:help|assistance|information)(?: (?:please|here|today|with something))*|help(?: me)?(?: please)?"
    r"|tenho (?:uma )?(?:duvida|pergunta)|i have (?:a |one )?(?:quick )?question"
)

# Palavras que cercam uma resposta sem mudar o que ela diz.
LEADING_FILLERS = (
    r"a+h+|o+h+|entao|bom|olha|bem|h+m+|hu+m+|(?:ha|rs|k)+|(?:he){2,}|um|uh|well|so|ei|oi|ola|hey|hi|hello|ok|okay|humm+"
    r"|obrigad[oa]|valeu|thanks|thank you|actually|na verdade|right|alright|anyway|ue|oxe|uai|eita"
    r"|pensando (?:bem|melhor)|on second thought"
)
TRAILING_FILLERS = (
    r"por favor|please|obrigad[oa]|thanks|thank you|valeu|entao|then|viu|cara|amig[oa]|moc[oa]"
    r"|minha filha|meu filho|querid[oa]|mano|parceiro|dear"
    r"|agora|now|mesmo|ne|man|mate|bro|dude|sir|for now|por enquanto|por hoje|for today"
    r"|my friend|meu (?:amigo|fi|filho|rei|bem)|minha (?:filha|fia|gente)|macho|mano|rapaz"
)
CONTRAST_WORDS = frozenset(
    {"mas", "porem", "contudo", "exceto", "menos", "but", "except", "however", "though", "although"}
)
# O que ainda é aceitar, depois do "sim": repetir o pedido, mandar seguir ou conferir os dados.
GOES_AHEAD = (
    f"{WISH_VERBS}|{RAISE_VERBS}|{LOWER_VERBS}|{CHANGE_VERBS}"
    r"|pode|podem|confirm\w*|continu\w*|segue|seguir|prosseg\w*|proceed|manda|mandar|envia|enviar"
    r"|faz|faca|fazer|do|send|submit|cert[oa]s?|corret[oa]s?|right|correct|agora mesmo|right now"
)
# O que adia ou condiciona o "sim" da oração anterior: "sim, se não tiver custo", "yes, wait".
CONDITIONS_A_YES = (
    r"(?:(?:e|and|mas|but|so) )?(?:se|caso|quando|desde que|contanto que|a menos que|a nao ser|depois (?:que|de)|assim que|logo que"
    r"|antes|espera|pera|perai|calma|um (?:minuto|momento|segundo|instante)|digo"
    r"|if|when|once|unless|until|after|before|as long as|provided|only if|wait|hold on|hang on|one (?:second|minute|moment)|let me|deixa eu)"
)
# "Tchau, espera, tenho mais uma pergunta": quem ainda pergunta ou pede não foi embora.
NOT_LEAVING_YET = (
    r"espera|pera|perai|calma|wait|hold on|hang on|duvidas?|perguntas?|questions?|(?:mais uma|outra|one more|another|last) (?:coisa|pergunta|duvida|thing|question)"
    r"|quero|queria|preciso(?! ir)|gostaria|want|need(?! to (?:go|run|leave))|reclamar|complain|esqueci|forgot|antes|before|ainda|still|qual|quanto|como|what|how"
)

# ------------------------------------------------------------------ dívidas

UNCERTAIN = (
    r"nao sei|nao lembro|nao me lembro|nao tenho certeza|talvez|acho que|depende|sei la"
    r"|not sure|i do not know|i do not remember|maybe|i guess|it depends|no idea|who knows"
)

# "não paguei o cartão" tem um "não" e quer dizer que há dívida. Por isso o que afirma
# vem antes do que nega, e cada lado tem verbo e objeto.
HAS_DEBT = (
    r"(?:ainda )?nao (?:paguei|quitei|consegui pagar|terminei de pagar)|ainda devo|ainda pago"
    r"|(?:tenho|possuo|com|tem) (?:\w+ ){0,2}(?:dividas?|debitos?|emprestimos?|financiamentos?"
    r"|consignados?|cartao atrasado|contas? atrasadas?|parcelas? atrasadas?|pendencias?)"
    r"|devo (?:sim|no|na|nos|ao|para|uns|umas|cerca|muito|dinheiro|r|\d+|um|uma|dois|tres|mil)"
    r"|(?:estou|to|ando) (?:devendo|endividad[oa]|negativad[oa]|inadimplente|no vermelho)"
    r"|devendo|negativad[oa]|inadimplente|endividad[oa]|nome sujo|nome no (?:spc|serasa)"
    r"|no (?:spc|serasa)|cartao (?:de credito )?(?:esta |ta )?atrasado"
    r"|(?:contas?|parcelas?|faturas?|emprestimo) (?:do cartao (?:de credito )?)?(?:esta |ta )?atrasad[oa]s?"
    r"|(?:pago|pagando) (?:um |uma |o |a |meu )?(?:emprestimo|financiamento|divida|consignado)"
    r"|divida (?:no|na|com|de)|dividas (?:no|na|com|de|sim)"
    r"|i (?:still )?owe|in debt|still paying|paying off|behind on|past due|overdue"
    r"|(?:have|got|with|carry) (?:\w+ ){0,3}(?:debts?|loans?|overdue bills?|unpaid bills?|arrears)"
    r"|(?:have not|did not|not yet) (?:paid|pay|finished paying)|maxed out"
)
NO_DEBT = (
    r"sem (?:nenhuma |qualquer |mais )?(?:dividas?|debitos?|emprestimos?|pendencias?)"
    r"|nao (?:tenho|possuo|tem) (?:mais |nenhuma |nenhum |qualquer )*(?:dividas?|debitos?"
    r"|emprestimos?|financiamentos?|pendencias?|nada (?:atrasado|em aberto))"
    r"|nenhuma divida|nenhum emprestimo|zero dividas?|nao devo(?: nada| mais)*"
    r"|nao (?:estou|to) (?:devendo|endividad[oa]|negativad[oa])"
    r"|tudo (?:pago|quitado|em dia)|contas em dia|quitei tud\w+|quitei (?:as|minhas) dividas"
    r"|(?:ja )?(?:paguei|quitei) tudo|nome limpo|nao tem nada em aberto"
    r"|(?:no|zero|without|without any|any) (?:\w+ )?(?:debts?|loans?)|debt free"
    r"|do not (?:have|owe)(?: any| anything| a)?(?: \w+)?(?: debts?| loans?| money)?"
    r"|(?:all|everything is|everything|fully) paid(?: off)?|paid (?:it |them )?(?:all )?off"
    r"|nothing (?:outstanding|overdue|owed)|owe (?:nothing|nobody|no one|no money)|never had (?:any )?debts?"
)
# Curtas demais para uma frase com outros assuntos; valem quando a pergunta é a dívida.
NO_DEBT_ANSWER = (
    r"(?:estou )?limp[oa]|quitad[oa]|quitei|(?:ja )?quitei|zero|nenhuma|nenhum|nao tenho"
    r"|nao possuo|nao ha|nunca|falso|none|nothing|not any|none at all|paid"
    r"|(?:tenho|devo|possuo|tem) (?:nao|nada)|i have (?:not|none|nothing)"
)
# "Student loans", "a mortgage", "algumas": respostas de quem tem, sem verbo nenhum.
HAS_DEBT_ANSWER = (
    r"(?:(?:just|only|so|apenas|somente) )?(?:(?:a|an|my|some|o|um|uma|meu|minha) )?"
    r"(?:(?:car|auto|student|personal|home|bank|credit card|small) )?"
    r"(?:loans?|mortgage|debts?|financiamentos?|emprestimos?|consignados?|dividas?)"
    r"(?: (?:do|da|de|for|on|no|na)(?: \w+){1,3})?"
    r"|(?:tenho )?(?:algum(?:as|a|ns)|muitas?|bastante|um pouco|um pouquinho|poucas)"
    r"|(?:i (?:do )?have )?(?:some|a few|many|several|a lot|a little|a couple)"
)
# O nome de uma dívida, sem dizer se ela está em dia.
DEBT_NAMES = (
    r"loans?|mortgages?|debts?|car (?:payment|note)s?|credit cards?"
    r"|dividas?|emprestimos?|financiamentos?|consignados?|hipotecas?|parcelas?"
)

# ------------------------------------------------------------------ rótulos do perfil

INCOME_LABELS = (
    r"ganho|ganhando|recebo|recebendo|renda|salario|remuneracao|faturo|faturamento|faturando"
    r"|tiro|tirando|entra|entram|pro labore|pensao|aposentadoria"
    # "I get 4,000", mas não "can I get 10k?", que pede um limite.
    r"|(?<=i )(?<!can i )(?<!could i )(?<!may i )(?<!do i )(?<!should i )get(?= \W?\d| about| around)"
    r"|(?<=i )(?:\w+ )?make|(?<=we )make|(?<=and )make|making|earn|earning|earnings|income"
    r"|salary|wages?|get paid|am paid|take home|bring home|revenue|pension"
)
EXPENSE_LABELS = (
    r"gasto|gastos|gastando|despesas?|custos?|comprometid[oa]|saem?|spend|spending|expenses?"
    r"|costs?|outgoings|outgo"
)
# Pagar uma coisa é um item da despesa, não o total dela.
EXPENSE_ITEMS = (
    r"aluguel|mercado|supermercado|luz|energia|agua|internet|condominio|escola|faculdade"
    r"|mensalidade|transporte|gasolina|combustivel|comida|alimentacao|plano de saude|farmacia"
    r"|remedios?|telefone|cartao|prestacao|iptu|ipva|baba|academia|streaming|lazer|contas?"
    r"|rent|mortgage|groceries|food|utilities|electricity|power|water|gas|phone|school|tuition"
    r"|daycare|childcare|insurance|transport|transportation|fuel|gym|subscriptions?|bills?"
)
# "Pago pensão" gasta; "recebo pensão" ganha. O verbo leva a palavra junto.
PAYING_VERBS = r"(?:pago|pagando|pay|paying)(?: (?:a |uma )?(?:pensao(?: alimenticia)?|pension))?"

NO_INCOME = (
    r"sem renda|sem salario|nao (?:tenho|possuo) (?:nenhuma )?(?:renda|salario)|nenhuma renda"
    r"|renda zero|nao (?:ganho|recebo) nada"
    r"|(?:no|zero|without|without any|without an) income|do not have (?:an |any )?income"
    r"|(?:do not|not) (?:earn|make|making|earning) anything|earn nothing"
)
NO_EXPENSES = (
    r"sem (?:gastos?|despesas?)|nao (?:tenho|possuo) (?:nenhum |nenhuma )?(?:gastos?|despesas?)"
    r"|nao gasto nada|(?:no|zero|without|without any) expenses|do not (?:have any expenses|spend anything)"
)
NOTHING_ANSWER = r"nada|zero|nenhum|nenhuma|nothing|none|nil|nada por enquanto|nothing (?:right now|yet)"

# ------------------------------------------------------------------ cadastro

SIGNUP_REQUEST = (
    r"(?:criar|abrir|abre|crio|abro|fazer|faco) (?:(?:uma|minha|a|um|o|meu) )?(?:nova )?(?:conta|cadastro)"
    r"|(?:me|quero) cadastrar|quero me cadastrar|criar perfil|quero testar"
    r"|nao (?:tenho|possuo) (?:uma |um |nenhum |nenhuma )?(?:conta|cadastro|cpf)"
    r"|nao sou cliente|ainda nao sou cliente|(?:ser|virar|me tornar) cliente|become a customer|sou nov[oa](?: aqui)?|nov[oa] cliente|nova conta"
    r"|sign up|signup|sign me up|register|join"
    r"|(?:create|open|make|set up|start) (?:an |a |my )?(?:new )?account|new account"
    r"|do not have (?:an |a |any )?(?:account|cpf)|not a customer|new customer"
    r"|(?:i am )?new here|not registered"
)
ALREADY_CUSTOMER = (
    r"ja (?:tenho|possuo|fiz|criei) (?:uma |um |minha |meu )?(?:conta|cadastro)|ja sou (?:cliente|cadastrad[oa])"
    r"|(?:atualizar|refazer|mudar|alterar) (?:o |meu )?cadastro"
    r"|already (?:have|created|opened|got) (?:an |my )?account|already (?:a customer|registered)"
    r"|existing customer|i have an account"
)
GENERATE_CPF = (
    r"gera|gere|gerar|inventa|inventar|qualquer um|qualquer|tanto faz|escolhe|escolha|voce escolhe"
    r"|nao sei|nao tenho|pula|pular"
    r"|generate|make (?:one|it) up|invent one|pick one|pick any|you (?:choose|pick|decide)|any"
    r"|anything|whatever|do not have (?:one|it|a cpf|any)|do not know|skip"
    r"|(?:create|make|get|give me|use|send me)(?: me)? (?:one|a number|a random (?:one|number)|a fake (?:one|number))"
    r"|make up (?:one|a (?:cpf|number|random number))|random|rather not|no idea|surprise me"
)
SKIP_ANSWER = (
    r"pular|pula|pule|nao quero|prefiro nao|deixa|sem cep|nao|nao tenho|nao sei"
    r"|skip|skip it|pass|rather not|i would rather not|no|no thanks|do not want|do not have"
    r"|(?:i )?do not know|none|whatever|no idea|tanto faz|sei la"
)
NAME_LEAD_INS = (
    r"(?:o )?meu nome(?: completo)? e|me chamo|(?:pode )?me chamar? de|eu sou(?: o| a)?|sou(?: o| a)?"
    r"|nome:?|aqui e(?: o| a)?"
    r"|my (?:full )?name is|my name's|i am|i'm|call me|you can call me|it is|it's|this is|name:?"
)
NAME_PARTICLES = frozenset("de da do das dos e del der di du van von la le y".split())
# Se uma destas aparece, a pessoa escreveu uma frase, não um nome.
NOT_IN_A_NAME = frozenset(
    """
    quero queria preciso gostaria ver meu minha meus qual quanto quando como onde porque nao sim ja
    sou estou tenho cliente conta limite cotacao dolar cpf nome para por com sem uma um isso aqui
    ajuda cadastro senha cartao voce eu ele ela que
    i want would like need my your the to is are was this that what how when where why not yes
    cancel stop account limit card help never mind already have customer name you it
    """.split()
)

# ------------------------------------------------------------------ o que muda com o país da conta


@dataclass(frozen=True)
class Dialect:
    """O que as mesmas palavras querem dizer em cada país. As listas de cima valem nos dois.

    Os trechos em texto são padrões, na mesma forma das listas. Vazio quer dizer que o país não
    acrescenta nada, e é por isso que a linha do Brasil lê exatamente o que sempre leu.
    """

    # O nome do dinheiro da conta, na boca de quem se queixa: "por que só 500 reais?".
    money_names: str = "reais|conto"
    # A moeda no fim de uma ordem curta: "aumentar limite para 5 mil dólares". "Reais" já está na lista
    # comum, e no Brasil um valor em dólares é outra moeda, que o fluxo é quem pergunta.
    money_in_an_order: frozenset[str] = frozenset()
    # A moeda de "$" e a de "peso", quando ninguém diz de onde. `None` onde a palavra não basta.
    bare_dollar: str | None = None
    bare_peso: str | None = None
    # Quem pergunta quanto vale a moeda da própria conta. Falta dizer contra qual.
    asks_own_rate: str = NEVER
    # "Ganho um salário mínimo" é um valor só onde ele é um só. O americano muda com o estado.
    one_minimum_wage: bool = True
    # Quantos pagamentos há em um ano: é o que transforma um período em um valor por mês.
    payments_a_year: Mapping[str, int] = field(default_factory=lambda: {"year": 1})
    # Como se diz cada um dos períodos que a lista comum não conhece.
    pay_periods: tuple[tuple[str, str], ...] = ()
    # Uma renda sem período, deste valor em diante, é a de um ano. `None` onde se fala por mês.
    yearly_from: Decimal | None = None
    # Algarismos que não são dinheiro só aqui, e valores que ninguém consegue somar ("six figures").
    not_money: str = NEVER
    no_single_value: str = NEVER
    income_labels: str = NEVER
    # Vínculos testados antes da lista comum, os que só respondem à pergunta e os de uma palavra.
    employment: tuple[tuple[EmploymentCode, str], ...] = ()
    employment_answers: tuple[tuple[EmploymentCode, str], ...] = ()
    employment_whole: Mapping[str, EmploymentCode] = field(default_factory=dict)
    # A pergunta é sobre dívida atrasada? Então ter um financiamento em dia não é um sim.
    only_late_debts: bool = False
    has_debt: str = HAS_DEBT
    no_debt: str = NO_DEBT
    no_debt_answer: str = NO_DEBT_ANSWER


BRAZILIAN = Dialect()

AMERICAN = Dialect(
    money_names="dollars?|bucks|dolar(?:es)?",
    money_in_an_order=frozenset({"dollars", "dollar", "bucks", "dolares", "dolar", "us", "usd"}),
    bare_dollar="USD",
    bare_peso="MXN",
    asks_own_rate=r"(?:the|o|do|of the) (?:us |american )?(?:dollar|dolar)(?: americano)?(?! (?:amount|sign|figure|canad|austral|bill))"
                  r"|(?:dollar|dolar) (?:rate|price|today|now|hoje|agora)",
    one_minimum_wage=False,
    payments_a_year={"year": 1, "half_month": 24, "two_weeks": 26, "week": 52},
    pay_periods=(
        ("two_weeks",
         r"every (?:two|2|other|second) weeks?|bi[- ]?weekly|(?:every|a|per) (?:fortnight|14 days|fourteen days)"
         r"|fortnightly|a cada (?:duas|2) semanas|a cada (?:14|quatorze|catorze) dias"
         r"|(?:de )?(?:duas|2) em (?:duas|2) semanas|/ ?(?:two|2) (?:weeks|wks)"),
        ("half_month",
         r"(?:twice|two times|2 times|2x) (?:a|per|each|every) month|semi[- ]?monthly"
         r"|(?:duas|2) vezes (?:por|ao|no) mes|2x (?:por|ao) mes"),
        ("hour",
         r"(?:an|a|per|each|every) (?:hour|hr)|hourly|/ ?(?:hour|hr|h|hora)|(?:por|a) hora"),
    ),
    yearly_from=Decimal(12_000),
    # O Customer ID são dois números de quatro algarismos: "AG-4827-1936".
    # E um telefone vem com espaços ou pontos: "555 123 4567" seriam os valores 555.123 e 4.567.
    not_money=r"ag[ ./_-]{0,3}\d{4}[ ./_-]{0,3}\d{4}|\(?\d{3}\)?[ .]\d{3}[ .]\d{4}(?!\d)|40[13] ?\(?[kb]\)?|w ?-? ?2|(?<!\$)1099(?= (?:contractor|worker|employee|income|job|work|form|basis))"
              r"|(?<=on )(?:a )?1099",
    no_single_value=r"(?:five|six|seven|5|6|7) figures?|(?:cinco|seis|sete|5|6|7) digitos",
    income_labels=r"social security|seguro social|disability(?: benefits)?|ssdi|ssi|(?:va|veterans?) benefits"
                  r"|gross|before taxes|bruto",
    employment=(
        ("RETIRED",
         r"retired|retiree|retirement|pensioner|on a pension|my pension|aposentad[oa]|aposentadoria|aposentei"),
        ("PART_TIME", r"part time|half time|meio periodo|meio expediente|tempo parcial|(?:parcial|part) time"),
        ("FULL_TIME", r"full time|tempo integral|periodo integral|expediente integral|tempo inteiro"),
        ("SELF_EMPLOYED",
         r"self employed|freelanc\w+|sole proprietor\w*|(?:own|have|run) an llc|my llc|my own boss|gig work\w*"
         r"|1099 (?:contractor|worker)|on a 1099|(?:doordash|door dash|instacart) (?:driver|shopper)|dasher"
         r"|(?:drive|driving|deliver|delivering|dash|shop) for (?:uber|lyft|doordash|door dash|instacart)"),
        # Vem antes: o "não" de "não trabalho" não nega a renda que vem depois dele.
        ("OTHER_INCOME",
         r"(?:not working|do not work|unemployed|no job|nao trabalho|sem (?:trabalho|trabalhar|emprego)|desempregad[oa])"
         r" (?:(?!no |any |sem |nenhuma |nao |not )\w+ ){0,4}(?:other income|outras? rendas?|outra fonte de renda)"),
        ("NO_INCOME",
         r"(?:no|zero|without|without any|do not have(?: any| an)?) income(?! tax)"
         r"|(?:sem|zero|nao tenho)(?: nenhuma| qualquer)? renda"),
        ("OTHER_INCOME",
         r"(?<!no )(?<!any )other income|(?<!sem )outras? rendas?|(?<!sem )outra fonte de renda"
         r"|(?:on|live on|living on|vivo d[eo]|vivo da) (?:social security|disability|ssdi|ssi|unemployment|my savings"
         r"|savings|investments|seguro social|investimentos)"
         r"|(?:live|living) off (?:\w+ )?(?:savings|investments|dividends|rent|rentals?)"),
        ("FULL_TIME", r"w ?2(?: employee| worker)?|active duty|(?:in|for) the (?:military|army|navy|air force|marines)"),
    ),
    # "Recebo social security" conta uma renda. Só na pergunta do trabalho diz do que a pessoa vive.
    employment_answers=(
        ("OTHER_INCOME",
         r"social security|seguro social|disability|disabled|ssdi|ssi|unemployment benefits?|seguro desemprego"
         r"|(?:va|veterans?) benefits|investments?|dividends?|rental income|savings|alimony|child support"
         r"|investimentos?|alugueis"),
        ("SELF_EMPLOYED", r"llc|1099|my own|gigs?|side jobs?"),
    ),
    employment_whole={
        "full": "FULL_TIME", "integral": "FULL_TIME", "w2": "FULL_TIME", "military": "FULL_TIME",
        "part": "PART_TIME", "parcial": "PART_TIME", "meio": "PART_TIME",
        "other": "OTHER_INCOME", "outra": "OTHER_INCOME", "pension": "RETIRED",
        "none": "NO_INCOME", "nothing": "NO_INCOME", "no income": "NO_INCOME", "sem renda": "NO_INCOME",
    },
    only_late_debts=True,
    has_debt=(
        r"past due|overdue|delinquent|in collections?|(?:with|sent to|went to|at) (?:a )?(?:collections?|debt collectors?|collection agency)"
        r"|collections? (?:account|agency|agencies|calls?)|charged? off|in arrears|arrears|unpaid (?:bills?|debts?|balances?)"
        r"|(?:behind|late) (?:on|with)|(?:a few|two|three|\d) months? (?:behind|late)|(?:i am|got|fell|a (?:bit|little)) behind"
        r"|(?:missed|skipped|late) (?:\w+ ){0,2}payments?|default(?:ed)?(?: on)?"
        r"|(?:have not|did not|not yet|can not|could not) (?:paid|pay|afford to pay|finished paying)"
        r"|atrasad[oa]s?|em atraso|vencid[oa]s?|em cobranca|na cobranca|cobradora|inadimplente|negativad[oa]"
        r"|nome sujo|devendo|(?:ainda )?nao (?:paguei|quitei|consegui pagar)"
    ),
    no_debt=(
        r"(?:no|zero|without|without any|any|never had|not any)(?: \w+){0,2} (?:debts?|loans?|collections?|late payments?|past due|overdue)"
        r"|debt free|do not (?:have|owe) (?:\w+ ){0,3}(?:debts?|loans?|money|past due|overdue|late|collections?)"
        r"|do not owe (?:anything|anyone|anybody)"
        r"|(?:nothing|none)(?: \w+){0,3} (?:past due|overdue|late|behind|in collections?|outstanding|owed)|nothing in collections?"
        r"|not (?:past due|overdue|late|behind|delinquent|in collections?)|never (?:been )?(?:late|behind|missed)(?: a payment)?"
        r"|(?:all|everything|it is all|fully)(?: is)? (?:paid|current|up to date|caught up)(?: off)?|paid (?:it |them )?(?:all )?off"
        r"|(?:pay|paid|paying|pays)(?: \w+){0,4} on time|always on time|up to date|caught up|(?:i am|are|is|stay) current|in good standing"
        r"|owe (?:nothing|nobody|no one|no money)"
        r"|sem (?:nenhuma |qualquer |mais )?(?:dividas?|debitos?|pendencias?)|nenhuma divida|zero dividas?|nao devo(?: nada| mais)*"
        r"|nao (?:tenho|possuo|tem|ha) (?:mais |nenhuma |nenhum |qualquer )*(?:dividas?|debitos?|pendencias?|atrasos?)"
        r"|(?:nada|nenhuma?|nao (?:esta|estou|estao|tem))(?: \w+){0,2} (?:atrasad[oa]s?|vencid[oa]s?|em atraso|em cobranca)"
        r"|(?:tudo|contas?|pago|pagas?|parcelas?)(?: \w+){0,3} em dia|tudo (?:pago|quitado)|quitei tud\w+|nome limpo"
    ),
    no_debt_answer=rf"{NO_DEBT_ANSWER}|(?:no )?i do not(?: have (?:any|one|that|it|those))?"
                   r"|(?:(?:ele|ela|esta|ta|estao|tudo|sempre) )*em dia|(?:(?:it|that|they) (?:is|are) )?(?:always )?(?:on time|current)",
)  # fmt: skip

DIALECTS: Mapping[CountryCode, Dialect] = {"BR": BRAZILIAN, "US": AMERICAN}


def dialect() -> Dialect:
    """O da conta deste turno."""
    return DIALECTS[get_country().code]
