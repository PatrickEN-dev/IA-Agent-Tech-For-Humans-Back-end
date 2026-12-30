"""Descobre em que idioma o cliente escreveu, sem chamar modelo nenhum.

Só dois idiomas, mensagens curtas e um custo assimétrico: trocar o idioma de quem não
pediu irrita mais do que manter o anterior por um turno. Por isso o detector se abstém
quando não há sinal claro ("ok", "10k", "CLT", "USD", "no", "Maria da Silva"), e quem
chama mantém o idioma que a conversa já tinha.
"""

import re

from src.i18n.catalog import Locale
from src.nlu.text import clauses, clean, compose, fold

# Só palavras que NÃO existem no outro idioma depois de tirar os acentos. Ficaram de fora
# de propósito: "no" (em + o), "a", "me", "do", "as", "for" (verbo ser/ir), "real",
# "total", "data", "use", "come", "time", "more", "to" ("tô" sem acento) e as que os
# brasileiros usam no dia a dia: "ok", "bye", "hey", "yes", "top", "show", "score", "app",
# "home office".
_ENGLISH = frozenset(
    """
    the my your what is are was were i am we they it its an and of on
    want would like need could should can not how much many when where
    why who which this that these those with from about have has had get give tell please
    thanks thank hello hi morning afternoon evening goodbye
    limit increase raise higher lower credit rate rates exchange dollar dollars pound pounds
    income earn earning salary make month monthly expenses spend spending rent kids kid children child
    dependents debt debts loan loans employed unemployed employee freelancer job work working retired
    account open create sign signup register birth birthday born name back stop never nothing none
    sure course right wrong correct english portuguese card stolen lost
    update profile interview improve check see know ask help today yesterday tomorrow cancel
    thousand hundred million twenty thirty forty fifty sixty seventy eighty ninety ten eleven twelve
    two three four five six seven eight nine
    """.split()
)

_PORTUGUESE = frozenset(
    """
    o os um uma uns umas meu minha meus minhas seu sua seus suas qual quais quanto quanta quantos quantas
    que eu voce voces ele ela nos isso isto esse essa este esta aquele
    quero queria preciso gostaria posso pode poderia consegue tenho tem ter sou estou sao ser foi
    nao sim obrigado obrigada valeu oi ola bom boa dia tarde noite tudo bem tchau
    limite aumentar aumento credito cotacao cambio dolar dolares libra libras moeda moedas
    renda ganho recebo salario gasto gastos despesa despesas aluguel filho filhos filha filhas
    dependente dependentes divida dividas devo emprestimo desempregado desempregada autonomo autonoma
    aposentado aposentada cartao roubaram
    conta criar abrir cadastro cadastrar nome nascimento nasci voltar cancelar parar sair
    para por com sem de da das dos na nas ao aos em mais menos agora hoje ontem amanha
    mil milhao milhoes reais cem duzentos trezentos vinte trinta quarenta cinquenta dez
    dois duas tres quatro cinco sete oito nove
    ingles portugues atualizar perfil entrevista melhorar ver saber ajuda ajudar falar fala
    certeza novo nova
    """.split()
) - {"reais"}
# "Reais" é o nome da moeda também em inglês ("£100 in reais"), e nós mesmos pedimos ao cliente
# que o escreva. Sozinho, ele passava a conversa inteira para o português.

# O que parece português em uma frase inglesa: o "um..." de quem hesita, o "yes na" e o "thank you o"
# da Nigéria, o "ta" (obrigado) dos britânicos e o endereço ditado. Só nestes lugares: "comecei em
# um emprego novo" também só tem palavras curtas, e é português.
_ENGLISH_USES = re.compile(
    r"^u+m+(?=\s*(?:$|[,.…]|\d))|(?<!\w)dot com(?!\w)|^(?:ok(?:ay)? |no |cheers |oh )?ta(?:[ -]ta)?(?: x+)?[\s.!]*$"
    r"|(?<!\w)(?:yes|no|ok|okay|thanks|thank you|please|abeg|later|hello|sorry|come)(?=,? (?:na|o+)(?!\w))"
    r",? (?:na|o+)(?!\w)"
)

# "Marco", "Abril", "April" e "May" são nomes de gente. Só dizem o idioma perto de um
# número ("15 de maio", "May 15").
_MONTHS: dict[str, Locale] = {
    **dict.fromkeys(
        "january february march april may june july august september october november december".split(),
        "en",
    ),
    **dict.fromkeys(
        "janeiro fevereiro marco abril maio junho julho agosto setembro outubro novembro dezembro".split(),
        "pt-BR",
    ),
}

# Partículas de sobrenome: em "Maria da Silva dos Santos" elas não dizem o idioma, e
# "Van Der Berg" não é inglês.
_NAME_PARTICLES = frozenset("de da do das dos e".split())

_WORD = re.compile(r"[^\W\d_]+")


def _looks_like_a_name(text: str) -> bool:
    """Duas ou mais palavras, todas com inicial maiúscula fora as partículas."""
    if re.search(r"\d|[?!.,:]\s*\S", text):
        return False
    words = _WORD.findall(compose(text))
    named = [word for word in words if fold(word) not in _NAME_PARTICLES]
    return len(named) >= 2 and all(word[0].isupper() for word in named)


def detect_language(text: str) -> Locale | None:
    """Idioma em que a mensagem foi escrita, ou `None` quando não há sinal claro.

    O vencedor precisa de folga: "qual o limit?" e "my limite" não decidem.
    """
    # Antes de `clean`, que abre "ta" em "esta". Com acento, "tá" é sempre português.
    words = clean(_ENGLISH_USES.sub(" ", compose(text).lower())).split()
    is_name = _looks_like_a_name(text)
    skipped = _NAME_PARTICLES if is_name else frozenset()
    near_a_number = any(char.isdigit() for char in text)

    votes: dict[Locale, int] = {"en": 0, "pt-BR": 0}
    for word in words:
        if word in skipped:
            continue
        if word in _ENGLISH:
            votes["en"] += 1
        elif word in _PORTUGUESE:
            votes["pt-BR"] += 1
        elif near_a_number and word in _MONTHS:
            votes[_MONTHS[word]] += 1

    winner: Locale = "en" if votes["en"] > votes["pt-BR"] else "pt-BR"
    loser = votes["pt-BR" if winner == "en" else "en"]
    # Um nome com uma palavra do vocabulário ("Rosa Rate") não chega a duas.
    minimum = 2 if is_name else 1
    return winner if votes[winner] >= max(minimum, 2 * loser + 1) else None


# ------------------------------------------------------------------ pedido explícito

_LANGUAGE_NAMES: dict[str, Locale] = {
    "english": "en",
    "ingles": "en",
    "portuguese": "pt-BR",
    "portugues": "pt-BR",
}
_NAME = "|".join(_LANGUAGE_NAMES)
_VERB = (
    r"speak|speaking|talk|talking|understand|answer|reply|respond|switch|change|continue|write|chat|use|prefer|do"
    r"|fala|falam|fale|falar|falo|falamos|falando|entendo|entender|conversar|conversa|responde|responda|responder|atende"
    r"|muda|mude|mudar|troca|troque|trocar|continua|continuar|continue|escreve|escreva|usar"
    r"|prefiro|prefere|passa|passar|coloca|bota"
)
# O pedido é a oração inteira, com no máximo umas palavras de apoio antes do verbo. É o que
# separa "pode falar em inglês?" de "minha professora fala inglês".
_LEAD = (
    r"please|can|could|would|will|may|shall|do|let|us|we|you|i|like|want|to|just|so|ok|hi|hello|hey"
    r"|now|only|is|it|possible|por|favor|pode|podem|podemos|poderia|consegue|conseguem|da|para|eu|voce"
    r"|voces|a|gente|quero|queria|gostaria|de|vamos|sera|que|tem|como|oi|ola|entao|agora|so|somente|e|mas"
    r"|and|but|nao|not|stop|pare|parem|parar|sabe|alguem|somebody|someone|anyone|there|here|ai|aqui|sei"
)
_REQUEST = re.compile(
    rf"^(?:(?:{_LEAD}) )*(?:(?:{_VERB}) )(?:\w+ ){{0,3}}?(?P<name>{_NAME})(?: (?P<rest>.*))?$"
)
_BARE = re.compile(
    rf"^(?:(?:not|nao|only|so|somente|apenas|yes|no|sim|in|em|please|por favor|agora|now|and|e"
    rf"|mas|but|or|ou) )*(?P<name>{_NAME})(?: (?:please|por favor|now|agora|only|instead|mesmo))*$"
)
# "me mostra meu limite em inglês" pede o idioma; "como se diz limite em inglês" não.
_TRAILING = re.compile(rf"\b(?:in|em) (?P<name>{_NAME})(?: (?:please|por favor|now|agora))?$")
_ABOUT_THE_LANGUAGE = re.compile(
    r"\b(?:say|mean|means|called|translate|word|diz|dizer|significa|chama|traduz|traduzir|palavra"
    r"|aula|aulas|curso|class|classes|course|lesson|lessons|teacher|professor|professora|learn"
    r"|learning|study|aprender|estudar|prova|test)\b"
)
# "O contrato está em inglês" descreve; "me mostra em inglês" pede.
_DESCRIBES = re.compile(
    r"\b(?:esta|estao|e|veio|vem|is|are|was|were|came|comes|written|escrit[oa])(?: \w+){0,2} (?:in|em) $"
)
_NEGATED = re.compile(r"\b(?:not|nao|never|nunca|stop|(?:para|pare|parem|parar) de)\b")
# "vocês não falam inglês?" quer inglês; "I don't speak English" não quer.
_YOU = re.compile(r"\b(?:you|voce|voces|alguem|anyone|someone|somebody)\b")


def _requested_in(clause: str) -> Locale | None:
    if _ABOUT_THE_LANGUAGE.search(clause):
        return None
    match = _REQUEST.match(clause) or _BARE.match(clause)
    if match is None:
        match = _TRAILING.search(clause)
        if match is None or _DESCRIBES.search(clause[: match.start("name")]):
            return None
    language = _LANGUAGE_NAMES[match["name"]]
    before = clause[: match.start("name")]
    if _NEGATED.search(before) and not _YOU.search(before):
        return "pt-BR" if language == "en" else "en"
    return language


def requested_language(text: str) -> Locale | None:
    """O cliente PEDIU um idioma ("pode falar em inglês?", "I don't speak Portuguese").

    A última oração vence: "not in English, in Portuguese please".
    """
    found = [language for clause in clauses(text) if (language := _requested_in(clause))]
    return found[-1] if found else None
