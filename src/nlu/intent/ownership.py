"""De quem é o limite de que se fala: do cliente ou de outra pessoa.

"Raise my wife's limit" tem tudo de um pedido, e mexer na conta de quem escreveu seria o erro mais caro
daqui. O dono aparece como parentesco ("o limite do meu filho"), como nome próprio ("John's limit") ou
como sujeito da frase ("meu cunhado pediu aumento").
"""

import re

from src.nlu import framing, lexicon
from src.nlu.amounts import scan
from src.nlu.constructions import LIMIT, SCORE
from src.nlu.fields import about_someone_else
from src.nlu.intent.vocabulary import BANKING_CONTEXT, LIMIT_OR_CREDIT, LOWER, RAISE
from src.nlu.text import clauses, clean, compose, fold

_THEM = (
    rf"(?:{lexicon.OTHER_PEOPLE}|{lexicon.DEPENDENT_NOUNS}|vizinh[oa]|colegas?|cunhad[oa]|net[oa]"
    r"|neighbou?r|colleague|coworker|cousin|uncle|aunt|nephew|niece|grand(?:son|daughter|ma|pa))"
)

# "O limite do meu filho" e "my wife's limit", que `clean` deixa como "my wife limit": o "meu" é do
# filho, e o limite é dele.
_LIMIT_OF_THEIRS = re.compile(
    r"(?<!\w)(?:limites? (?:de credito )?del[ea]s?"
    r"|limite?s? (?:de credito )?(?:d[aeo]s?|para(?: [oa]s?)?|for|of) (?:(?:meus?|minhas?|my|the) )?"
    rf"(?:{_THEM}|cpf|him|her|them)"
    rf"|(?:{_THEM}|his|her|their) (?:credit |card )?limits?)(?!\w)"
)

MY_LIMIT = re.compile(r"(?<!\w)(?:meu|my) (?:credit |card )?limite?(?!\w)")

_PEOPLE = (
    rf"{lexicon.OTHER_PEOPLE}|filh[oa]|vizinh[oa]|cunhad[oa]|net[oa]|soci[oa]|colega|inquilin[oa]|funcionari[oa]|client[ea]|patra[oa]|genro|nora|afilhad[oa]"
    r"|son|daughter|kid|child|cousin|uncle|aunt|neighbou?r|grandmother|grandfather|grandma|grandpa"
    r"|coworker|colleague|tenant|landlord|employee|client|nephew|niece|in law|buddy"
)

# "My wife's limit" perde o apóstrofo em `clean` e vira "my wife limit", que parecia "my limit".
_THEIR_LIMIT = re.compile(
    rf"(?<!\w)(?:{_PEOPLE}) (?:\w+ )?(?:{LIMIT}|{SCORE}|credit)(?!\w)"
    # "O limite do cartão adicional do meu filho", "the limit on my son's card".
    rf"|(?<!\w)(?:{LIMIT}|{SCORE}|credito|cartao|card) (?:(?:adicional|do cartao|do cartao adicional) )?(?:d[aeo]|of|on|for)"
    rf" (?:(?:o|a|the) )?(?:(?:meu|minha|my|our|nosso|nossa) )?(?:{_PEOPLE})(?!\w)"
)

# "Meu cunhado pediu aumento": o sujeito é outra pessoa.
_THEY_DID = re.compile(
    rf"(?:(?:e|and|but|mas|so|also|o|a|the) )*(?:meus?|minhas?|my) (?:{_PEOPLE})(?: \w+){{1,}}"
)

_ABOUT_CREDIT = lexicon.alternatives(rf"{LIMIT_OR_CREDIT}|{SCORE}|aumento|increase|raise")

MY_OWN = re.compile(
    rf"(?<!\w)(?:meus?|minhas?|my) (?:(?!(?:{_PEOPLE}) )\w+ ){{0,2}}?(?:{LIMIT}|{SCORE}|credito?|renda|salario|income|salary)(?!\w)"
)


def is_someone_elses(clause: str, position: int) -> bool:
    """ "Minha mãe quer aumentar o limite dela": o pedido não é sobre a conta do cliente."""
    theirs = (
        about_someone_else(clause, position)
        or _THEIR_LIMIT.search(clause) is not None
        or (_THEY_DID.match(clause) is not None and _ABOUT_CREDIT.search(clause) is not None)
    )
    return theirs and MY_OWN.search(clause) is None


# Coisas que também "têm" limite. O que sobra antes de "'s limit" é o nome de alguém.
_NOT_A_PERSON = frozenset(
    """
    card account bank company credit score system app policy plan visa mastercard month year week day
    today tomorrow yesterday it that this what who he she there here let everyone everybody one
    """.split()
)

_THE_LIMIT = r"(?:(?:new|current|own|total|credit|card|card's) ){0,2}limits?(?!\w)"

# "John's limit", "Mr. Smith's credit limit". O apóstrofo some em `clean`, e "raise john limit to
# 9000" virava uma proposta na conta de quem escreveu.
_NAMED_LIMIT_EN = re.compile(rf"(?:(?:mr|mrs|ms|dr)\.? )?(?<!\w)(?P<who>[^\W\d_]+)(?:'s|(?<=s)') (?={_THE_LIMIT})")

# No celular o apóstrofo não vem: "raise johns limit". Sem ele, só o verbo na frente diz que é posse.
_NAMED_LIMIT_BARE = re.compile(
    rf"(?<!\w)(?:{RAISE}|{LOWER}|set|change|check|see|show(?: me)?|what is|whats) "
    rf"(?P<who>[^\W\d_]{{3,}}s) (?={_THE_LIMIT})"
)

_BARE_BUT_NOT_A_NAME = frozenset(
    "this his its ours yours cards accounts todays months years banks credits previous plus less pls various".split()
)

# "O limite do João": em português a maiúscula é o que separa a pessoa do cartão.
_NAMED_LIMIT_PT = re.compile(
    r"(?P<limit>\b[Ll]imite(?: de cr[ée]dito)? )d[aeo] (?P<who>[A-ZÀ-Ý][a-zà-ÿ]+)(?: [A-ZÀ-Ý][a-zà-ÿ]+)*"
)

_CAPITALISED_THINGS = frozenset(
    "cartao banco conta credito visa mastercard nubank itau bradesco santander inter caixa pix score cliente".split()
)


def name_as_friend(text: str) -> str:
    """Troca o nome próprio por "my friend", que o resto das regras já sabe que é outra pessoa."""

    def in_english(match: re.Match[str]) -> str:
        return match.group() if match["who"] in _NOT_A_PERSON else "my friend's "

    def bare(match: re.Match[str]) -> str:
        who = match["who"]
        if who in _BARE_BUT_NOT_A_NAME or BANKING_CONTEXT.search(who):
            return match.group()
        return f"{match.group()[: match.start('who') - match.start()]}my friend's "

    def in_portuguese(match: re.Match[str]) -> str:
        return match.group() if fold(match["who"]) in _CAPITALISED_THINGS else f"{match['limit']}do meu amigo"

    if (portuguese := _NAMED_LIMIT_PT.sub(in_portuguese, compose(text))) != compose(text):
        return portuguese
    folded = fold(text)
    named = _NAMED_LIMIT_BARE.sub(bare, _NAMED_LIMIT_EN.sub(in_english, folded))
    # Sem nome nenhum, o texto segue como veio: os acentos ainda separam "tô" de "to".
    return text if named == folded else named


def is_for_someone_else(text: str) -> bool:
    """O limite, ou o valor citado, é de outra pessoa ("raise my wife's limit", "my wife wants to
    raise hers to 9000", "raise John's limit"). Sem valor na oração, só a posse decide."""
    if framing.names_another_owner(text) and MY_OWN.search(clean(text)) is None:
        # A classificação já se cala com "o limite da joana". Sem isto o fluxo não dizia por quê.
        return True
    text = name_as_friend(text)
    return any(
        (_LIMIT_OF_THEIRS.search(clause) is not None and MY_LIMIT.search(clause) is None)
        or is_someone_elses(clause, found[0].start if (found := scan(clause).found) else 0)
        for clause in clauses(text)
    )
