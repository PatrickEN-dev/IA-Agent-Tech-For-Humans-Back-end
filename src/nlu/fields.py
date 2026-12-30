"""Um campo por função: CPF, vínculo, dependentes, dívidas, sim/não, moedas.

As respostas erradas daqui não pareciam erros: "tenho 2 filhos e não tenho dívidas" virava
zero filhos, "sim, não paguei o cartão" virava sem dívidas, e a data de nascimento na
mesma frase estragava o CPF. O que as três tinham em comum era ler a mensagem como um saco
de palavras. Aqui a negação vale para a oração em que está, e um número só conta para o
campo quando está ao lado do substantivo certo.
"""

import re
from dataclasses import dataclass
from decimal import Decimal

from src.nlu import lexicon
from src.nlu.amounts import LocatedAmount, scan
from src.nlu.control import control
from src.nlu.dates import DateMatch, extract_date, find_dates
from src.nlu.lexicon import EmploymentType
from src.nlu.text import clauses, clean, compose, fold
from src.utils.cpf import is_valid_cpf, strip_cpf

__all__ = [
    "CpfMatch",
    "CurrencyRequest",
    "DateMatch",
    "EmploymentType",
    "extract_boolean",
    "extract_cpf",
    "extract_currencies",
    "extract_date",
    "extract_debts",
    "extract_dependents",
    "extract_employment",
    "without_identity",
]

# ------------------------------------------------------------------ CPF


@dataclass(frozen=True)
class CpfMatch:
    value: str  # só dígitos
    valid: bool  # os dígitos verificadores batem


_CPF = re.compile(r"(?<![\d])\d{3}[.\s-]{0,3}\d{3}[.\s-]{0,3}\d{3}[.\s-]{0,3}\d{2}(?![\d])")


def _without_dates(text: str) -> str:
    folded = list(fold(text))
    for parts in find_dates(text):
        folded[parts.start : parts.end] = "|" * (parts.end - parts.start)
    return "".join(folded)


def extract_cpf(text: str) -> CpfMatch | None:
    """O CPF da mensagem, mesmo com uma data ou um valor na mesma frase.

    Procura onze dígitos em forma de CPF, em vez de juntar todos os dígitos do texto:
    "nasci em 15/05/1990 e meu cpf é ..." era lido como 15051990529. Doze dígitos não são
    um CPF com um sobrando. Entre dois candidatos, fica o que passa na conta.
    """
    candidates = [strip_cpf(match.group()) for match in _CPF.finditer(_without_dates(text))]
    if not candidates:
        return None
    value = next((candidate for candidate in candidates if is_valid_cpf(candidate)), candidates[0])
    return CpfMatch(value, is_valid_cpf(value))


def without_identity(text: str) -> str:
    """A mensagem sem o CPF e sem a data completa: o que sobra é o pedido que veio junto.

    "Quero 12 mil de limite, meu cpf é ..." guarda o pedido para depois do login, e guardá-lo
    não pode significar guardar a credencial.
    """
    # `fold` tem o comprimento de `compose`, então as posições valem nos dois.
    kept = list(compose(text))
    spans = [(parts.start, parts.end) for parts in find_dates(text)]
    spans.extend(match.span() for match in _CPF.finditer(_without_dates(text)))
    for start, end in spans:
        kept[start:end] = " " * (end - start)
    return " ".join("".join(kept).split())


# ------------------------------------------------------------------ sim ou não


def extract_boolean(text: str) -> bool | None:
    """Sim ou não explícito. "sim, mas..." e "cancelar" devolvem `None`."""
    return {"yes": True, "no": False}.get(control(text) or "")


# ------------------------------------------------------------------ vínculo

_EMPLOYMENT = [(kind, lexicon.alternatives(p)) for kind, p in lexicon.EMPLOYMENT_PATTERNS]
_SOMEONE_ELSE = re.compile(
    rf"(?<!\w)(?:(?:meu|minha|my|o|a|the|his|her) )?(?:{lexicon.OTHER_PEOPLE})(?!\w)"
)
_MYSELF = lexicon.alternatives(
    r"eu|i|we|sou|estou|trabalho|ganho|recebo|gasto|pago|tenho|quero|earn|spend|pay"
)
# "Eu era CLT" e "I was unemployed" contam o que já acabou.
_NOT_ANYMORE = re.compile(
    r"(?<!\w)(?:nao|not|nunca|never|deixei de ser|era|estava|(?:was|were)(?! hired)|used to be)(?: \w+){0,2} $"
)
_ANSWER_LEAD = re.compile(
    r"^(?:(?:eu|i|sou|estou|trabalho|como|com|no|na|de|em|am|work|as|a|an|in|um|uma|for|the) )+"
)


def about_someone_else(clause: str, position: int | None = None) -> bool:
    """A oração fala do marido, da mãe, da sócia. Os dados deles não são os do cliente."""
    before = clause if position is None else clause[:position]
    other = None
    for other in _SOMEONE_ELSE.finditer(before):  # noqa: B007 - interessa a última
        pass
    return other is not None and not _MYSELF.search(before[other.end() :])


def stated_employment(text: str) -> EmploymentType | None:
    """O vínculo que a frase declara, sem adivinhar por uma palavra solta."""
    parts = clauses(text)
    for kind, pattern in _EMPLOYMENT:
        for clause in parts:
            for match in pattern.finditer(clause):
                negated = _NOT_ANYMORE.search(clause[: match.start()])
                if not negated and not about_someone_else(clause, match.start()):
                    return kind
    return None


def extract_employment(text: str) -> EmploymentType | None:
    """Resposta a "qual seu tipo de trabalho?", inclusive de uma palavra ("federal")."""
    stated = stated_employment(text)
    parts = clauses(text)
    if stated or len(parts) != 1:
        return stated
    answer = _ANSWER_LEAD.sub("", parts[0])
    return lexicon.EMPLOYMENT_WHOLE_ANSWER.get(answer)


# ------------------------------------------------------------------ dependentes

_COUNT_WORDS = {**lexicon.UNITS, **lexicon.TEENS, "a": 1, "an": 1, "couple of": 2, "casal de": 2}
_NUMBER = r"\d{1,3}|" + "|".join(sorted(_COUNT_WORDS, key=len, reverse=True))
_NOUN = rf"(?:(?:{lexicon.DEPENDENT_ADJECTIVES}) )?(?:{lexicon.DEPENDENT_NOUNS})"
_NUMBER_OF = re.compile(rf"(?<!\w)(?P<n>{_NUMBER}) (?:(?:outr[oa]s?|other|more) )?(?P<noun>{_NOUN})(?!\w)")
_NOUN_COUNT = re.compile(
    rf"(?<!\w)(?:{lexicon.DEPENDENT_NOUNS}) (?:sao |are |is |e )?(?P<n>\d{{1,2}})(?! ?(?:anos?|years?|mil|k)\b)(?!\w)"
)
_OWN_CHILD = re.compile(
    r"(?<!\w)(?:meu|minha|my|tenho|have) (?:filh[oa]|filhinh[oa]|son|daughter|kid|child)(?!\w)"
)
_TWINS = lexicon.alternatives("gemeos|gemeas|twins")
_ZERO_DEPENDENTS = lexicon.alternatives(
    r"(?:sem|nenhum|nenhuma|zero) (?:filh[oa]s?|dependentes?|criancas?)"
    r"|nao (?:tenho|possuo|tem) (?:nenhum |nenhuma |qualquer |mais )?(?:filh[oa]s?|dependentes?|criancas?)"
    r"|nao tenho ninguem|ninguem depende|moro sozinh[oa]|so eu|so eu mesm[oa]|apenas eu|somente eu"
    r"|(?:no|zero|without|without any) (?:kids?|child|children|dependents?|dependants?)"
    r"|do not have (?:any |a )?(?:kids?|child|children|dependents?|dependants?)"
    r"|childless|just me|only me|just myself|live alone|living alone|by myself|no one depends"
    r"|nobody depends|no one relies|nobody relies"
)
# "não tenho filhos, mas sustento meus pais": quem ela sustenta depende dela.
_SUPPORTS = re.compile(
    r"^.*?(?<!\w)(?:sustento|cuido d[aeo]s?|i support|i take care of|i look after|supporting) "
)
_ZERO_ANSWER = re.compile(
    r"(?:nenhum|nenhuma|zero|nada|ninguem|nao tenho|nao possuo|nao|none|nobody|no one|nil"
    r"|i do not|i do not have any|not any|no|nope|nah|n)"
)
_BARE_COUNT = re.compile(
    rf"(?:(?:sao|tenho|temos|so|apenas|somente|uns|umas|acho que|toda|semana|just|only|i have|have"
    rf"|there are|we have|about|like|minha|esposa|e|mais|um total de|total de) )*(?P<n>-?\d{{1,3}}|{_NUMBER})"
    r"(?: (?:pessoas?|people|no total|ao todo|no momento|agora|in total|right now|at the moment"
    r"|now|of them|deles|delas))*"
)
_ABOUT_MONEY = lexicon.alternatives(
    r"ganho|recebo|gasto|renda|salario|despesas?|pago|earn|make|spend|income|salary|expenses|pay|limite?"
)


_RELATIVE = re.compile(rf"(?:(?:minha|meu|a|o|my) )?(?:{lexicon.RELATIVES})")
_PARENTS = re.compile(r"(?:(?:meus|my) )?(?:pais|parents)")
_LIST_LEAD = re.compile(r"^(?:(?:so|apenas|somente|sao|tenho|just|only|i have|have|there is|it is|e|and) )+")
_LIST_BREAK = re.compile(r" (?:e|and|mais|plus|com|with|e mais|and also) ")


def _count(word: str) -> int:
    return _COUNT_WORDS[word] if word in _COUNT_WORDS else int(word)


def _count_people(parts: list[str]) -> int | None:
    """ "minha esposa e 2 filhos" são três: cônjuge e pais também podem ser dependentes.

    Só vale quando a resposta inteira é a lista. "moro com minha esposa e 2 filhos" conta
    onde a pessoa mora, e quem depende dela continua sendo os dois filhos.
    """
    total = 0
    relatives = False
    for clause in parts:
        for person in _LIST_BREAK.split(_LIST_LEAD.sub("", clause)):
            if _RELATIVE.fullmatch(person):
                total, relatives = total + 1, True
            elif _PARENTS.fullmatch(person):
                total, relatives = total + 2, True
            elif _OWN_CHILD.fullmatch(person):
                total += 1
            elif match := re.fullmatch(rf"({_NUMBER})(?: {_NOUN})?", person):
                total += _count(match[1])
            else:
                return None
    return total if relatives else None


def _stated_total(parts: list[str]) -> int | None:
    """ "três: esposa e dois filhos" diz o total e depois a lista; somar os dois daria seis."""
    head = re.fullmatch(_NUMBER, parts[0]) if len(parts) > 1 else None
    if head and _count_people(parts[1:]) == _count(head[0]):
        return _count(head[0])
    return None


def _count_named(parts: list[str]) -> int | None:
    total = 0
    found = False
    for clause in parts:
        if _TWINS.search(clause):
            return 2
        for match in _NUMBER_OF.finditer(clause):
            total += _count(match["n"])
            found = True
        if not found and (after_noun := _NOUN_COUNT.search(clause)):
            total, found = int(after_noun["n"]), True
    if found:
        return total
    return 0 if any(_ZERO_DEPENDENTS.search(clause) for clause in parts) else None


def count_dependents(text: str) -> int | None:
    """Dependentes que a frase nomeia ("um filho e uma filha"). Nunca um número solto."""
    parts = clauses(text)
    if (total := _stated_total(parts)) is not None:
        return total
    named = _count_named(parts)
    supported = [_count_people([c[m.end() :]]) for c in parts if (m := _SUPPORTS.match(c))]
    if any(supported):
        return (named or 0) + sum(count or 0 for count in supported)
    return named


def extract_dependents(text: str) -> int | None:
    """Resposta a "quantos dependentes você tem?".

    Prefere o número colado em filho/kid/dependente. Um número solto só vale se a oração
    não falar de dinheiro nem de idade: "na verdade ganho 7 mil" não são sete dependentes.
    """
    parts = clauses(text)
    people = _stated_total(parts) or _count_people(parts)
    if people is not None:
        return people
    named = count_dependents(text)
    if named is not None:
        return named

    if parts and _ZERO_ANSWER.fullmatch(parts[0]):
        # "não, só 2" e "não tenho dívidas": o resto da frase decide.
        rest = [m for c in parts[1:] if (m := _BARE_COUNT.fullmatch(c))]
        return _count(rest[0]["n"]) if rest else 0

    for clause in parts:
        if children := len(_OWN_CHILD.findall(clause)):
            return children

    signed = re.fullmatch(r"\s*-\s?(\d{1,3})\s*", text)
    if signed:
        return -int(signed.group(1))
    if any(_ABOUT_MONEY.search(clause) for clause in parts) or _has_money(text):
        return None
    for clause in parts:
        if match := _BARE_COUNT.fullmatch(clause):
            return _count(match["n"])
    return None


def _has_money(text: str) -> bool:
    return any(
        item.amount.currency or item.amount.value >= 1_000
        for item in scan(text).found
    )


# ------------------------------------------------------------------ dívidas

_HAS_DEBT = lexicon.alternatives(lexicon.HAS_DEBT)
_NO_DEBT = lexicon.alternatives(lexicon.NO_DEBT)
_NO_DEBT_ANSWER = re.compile(rf"(?:nao |no |mas |but )?(?:{lexicon.NO_DEBT_ANSWER})(?: (?:nao|graças))?")
_UNCERTAIN = lexicon.alternatives(lexicon.UNCERTAIN)
_HAS_DEBT_ANSWER = re.compile(rf"(?:{lexicon.HAS_DEBT_ANSWER})")
# "não estou no serasa", "I'm not in debt": a negação vale para a dívida que vem depois. Só
# quando ela não faz parte da pista ("não paguei o cartão" já é uma dívida).
_DENIED = re.compile(r"(?<!\w)(?:nao|not|nunca|never|nem)(?: \w+){0,2} $")
_LEADING_YES = re.compile(
    r"(?:ah |entao |infelizmente |unfortunately )*"
    r"(?:sim|yes|yeah|yep|claro|tenho|devo|possuo|infelizmente|unfortunately|sadly"
    # "I don't" e "I have none" começam igual a "I do" e "I have some".
    r"|(?:i do|i have)(?! (?:no|not|none|nothing|never|zero)\b))(?!\w)"
    # "devo informar?" pergunta sobre um dever, não admite uma dívida.
    r"(?! (?:que|limpo|nada|nao|nenhum\w*|zero|\w+(?:ar|er|ir))\b)"
)
# "no momento sim": aqui o "no" é a preposição portuguesa. O inglês só vale sozinho ou antes
# de uma palavra inglesa.
_LEADING_NO = re.compile(
    r"(?:ah |hmm )*(?:(?:nao|nope|nah|nunca|never|none|nenhuma|nenhum)(?!\w)(?! (?:sei|lembro|no|na)\b)"
    r"|no(?:$| (?:i|we|not|never|thanks|sir|way|nothing|none)\b)|not (?:anymore|any more|at the moment"
    r"|right now|currently|now|at all))"
)
# "não, só o financiamento do carro" nega e admite na mesma resposta. Perguntar de novo é
# melhor do que dar ou tirar 200 pontos por adivinhação.
_EXCEPT = re.compile(
    r"^(?:mas |but )?(?:so|apenas|somente|menos|exceto|tirando|fora|just|only|except|besides)"
    r"(?: (?:tenho|i have|for|o|a|os|as|um|uma|uns|umas|meu|minha|my|the|some))*"
    r" (?:(?:car|auto|student|personal|home|credit) )?(?:cartao|cartoes|financiamentos?|emprestimos?"
    r"|consignados?|parcelas?|faturas?|cards?|mortgage|loans?|installments?)(?!\w)"
)


def debts_statement(text: str) -> bool | None:
    """O que a frase afirma sobre dívidas, exigindo que ela fale de dívida."""
    answers = set()
    for clause in clauses(text):
        if about_someone_else(clause):
            continue
        # "não tenho nenhuma dívida" contém "tenho nenhuma dívida": a negação vem antes.
        if _NO_DEBT.search(clause):
            answers.add(False)
        elif match := _HAS_DEBT.search(clause):
            answers.add(_DENIED.search(clause[: match.start()]) is None)
    # "sem dívidas, só o financiamento do carro que ainda pago": as duas coisas, sem adivinhar.
    return answers.pop() if len(answers) == 1 else None


def extract_debts(text: str) -> bool | None:
    """Resposta a "você tem alguma dívida em aberto?".

    O começo decide antes de qualquer negação solta: em "sim, não paguei o cartão" e
    "tenho sim, nada grave" o "não" e o "nada" falam de outra coisa.
    """
    parts = clauses(text)
    if not parts:
        return extract_boolean(text)

    stated = debts_statement(text)
    first = parts[0]
    if stated is not True and any(_EXCEPT.match(clause) for clause in parts[1:]):
        return None
    if stated is not None:
        return stated
    if _UNCERTAIN.search(first):
        return extract_boolean(text)
    if _HAS_DEBT_ANSWER.fullmatch(first):
        return True
    if any(_NO_DEBT_ANSWER.fullmatch(clause) for clause in parts):
        return False
    if clean(text) in {"s", "ss", "y"} or _LEADING_YES.match(first):
        return True
    if _LEADING_NO.match(first):
        return False
    return extract_boolean(text)


# ------------------------------------------------------------------ moedas


@dataclass(frozen=True)
class CurrencyRequest:
    amount: Decimal | None  # quanto converter, já na moeda de `codes[0]`
    codes: tuple[str, ...]  # num par, origem e destino; numa lista, a ordem do texto
    is_pair: bool  # "dólar em reais" é um par; "dólar e euro" são duas cotações
    # Moeda que existe mas não é atendida, ou "peso" sem dizer de onde.
    unsupported: str | None = None


_CURRENCY = re.compile(
    "|".join(
        [rf"(?P<UNSUPPORTED>(?<!\w)(?:{lexicon.UNSUPPORTED_CURRENCIES})(?!\w))"]
        + [
            rf"(?P<{code}>(?<!\w)(?:{names})(?!\w)|{symbols})"
            for code, names in lexicon.CURRENCY_NAMES
            for symbols in [
                "|".join(p for c, p in lexicon.CURRENCY_SYMBOLS if c == code) or r"(?!)"
            ]
        ]
    )
)
_REAL = re.compile(
    rf"(?:(?<=\d)\s?|(?<!\w)(?:{lexicon.REAL_BEFORE})\s+|^\W*|[/\-]\s?)(?P<real>real)"
    rf"(?=\W*$|\s*[,.;!?/\-]|\s+(?:{lexicon.REAL_AFTER})(?!\w))"
)
_NOT_THE_CURRENCY = re.compile(r"(?:for|tempo|time|vida|na|valor)\s+real(?!\w)")
_DIRECTION = re.compile(
    r"(?<!\w)(?:para|pra|pro|em|to|in|into|vs|versus|contra|against|x|por|per)(?!\w)|[/>→]|^\s*-?\s*$"
)
# "$100 in reais", "R$ 500 to $": o cifrão sozinho não diz a moeda, a não ser de um lado de uma
# conversão com o real do outro. "De $3000 para R$ 5000" traz dois valores, e é um limite mudando.
_BARE_DOLLAR = re.compile(r"(?<![a-z\d])\$")
_THOUSANDS, _INTO = r"(?: ?(?:k|mil|thousand|grand))?", r"(?:to|in|into|em|para|pra)"
_REAL_AFTER_DOLLAR = re.compile(
    rf" ?[\d.,]*{_THOUSANDS} {_INTO} (?:r\$(?! ?\d)|reais|real|brl|brazilian)"
)
_REAL_BEFORE_DOLLAR = re.compile(rf"(?:r\$ ?[\d.,]+|reais|real|brl){_THOUSANDS} {_INTO} $")
_HOW_MANY = re.compile(r"(?<!\w)(?:how many|quant[oa]s)\s+$")


def _name_the_dollar(text: str) -> str:
    folded = fold(text)
    for dollar in _BARE_DOLLAR.finditer(folded):
        before, after = folded[: dollar.start()], folded[dollar.end() :]
        converts_back = _REAL_BEFORE_DOLLAR.search(before) and not after.strip(" ?!.")
        if _REAL_AFTER_DOLLAR.match(after) or converts_back:
            return f"{text[: dollar.start()]}US{text[dollar.start() :]}"
    return text


def _currency_positions(text: str) -> tuple[list[tuple[int, int, str]], str | None]:
    # Hífen vira espaço ("canadian-dollar") sem mexer nos índices.
    folded = fold(text)
    hits = [
        (match.start(), match.end(), match.lastgroup or "")
        for match in _CURRENCY.finditer(folded)
    ]
    if not _NOT_THE_CURRENCY.search(folded):
        hits.extend((m.start("real"), m.end("real"), "BRL") for m in _REAL.finditer(folded))
    hits = [
        hit
        for hit in sorted(hits)
        if not any(o is not hit and o[0] <= hit[0] and hit[1] <= o[1] and o != hit for o in hits)
    ]
    unsupported = next((folded[s:e] for s, e, code in hits if code == "UNSUPPORTED"), None)
    return [hit for hit in hits if hit[2] != "UNSUPPORTED"], unsupported


def _amount_for(located: tuple[LocatedAmount, ...], code: str) -> LocatedAmount | None:
    return next((item for item in located if item.amount.currency == code), None)


def extract_currencies(text: str) -> CurrencyRequest:
    """Quanto, de qual moeda para qual.

    "quanto é 100 dólares em reais?" -> 100, USD para BRL; "how many reais for 250
    pounds?" pergunta ao contrário e também sai como GBP para BRL.
    """
    text = _name_the_dollar(compose(text))
    folded = fold(text)
    positions, unsupported = _currency_positions(text)
    codes = list(dict.fromkeys(code for _, _, code in positions))
    located = scan(text).found

    is_pair = False
    if len(codes) == 2:
        first = next(hit for hit in positions if hit[2] == codes[0])
        second = next(hit for hit in positions if hit[2] == codes[1])
        asks_for_first = _HOW_MANY.search(folded[: first[0]])
        amount_on_second = _amount_for(located, codes[1])
        if asks_for_first or (amount_on_second and not _amount_for(located, codes[0])):
            # "quantos dólares compro com 500 reais": a primeira citada é o destino.
            is_pair = bool(asks_for_first or _DIRECTION.search(folded[first[1] : second[0]]))
            if is_pair:
                codes.reverse()
        else:
            is_pair = bool(_DIRECTION.search(folded[first[1] : second[0]]))

    amount = None
    if codes:
        named = _amount_for(located, codes[0])
        plain = [item for item in located if item.amount.currency is None]
        if named:
            amount = named.amount.value
        elif len(located) == 1 and plain and plain[0].amount.kind == "absolute":
            amount = plain[0].amount.value
    return CurrencyRequest(amount, tuple(codes), is_pair, unsupported)
