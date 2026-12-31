"""Vários campos do perfil financeiro em uma frase só.

"Ganho 8 mil, sou CLT, gasto 3 mil, dois filhos, sem dívidas" responde às cinco perguntas
da entrevista. Perguntar de novo o que a pessoa acabou de dizer é o que faz um assistente
parecer um formulário.

Cada valor pertence ao rótulo mais próximo da mesma oração. Antes o recorte era de 40
caracteres depois do rótulo, e "minha renda é a mesma, mas agora tenho 3 filhos" anotava
uma renda de R$ 3,00. O que não tem dono não é adivinhado: vai para `problems` com o
motivo, e a conversa pergunta. Errar a renda de alguém em silêncio é pior do que fazer
mais uma pergunta.
"""

import re
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

from src.country import get_country
from src.nlu import lexicon
from src.nlu.amounts import CORRECTION, Amount, LocatedAmount, is_refused, scan
from src.nlu.fields import (
    about_someone_else,
    count_dependents,
    debts_statement,
    extract_debts,
    extract_dependents,
    extract_employment,
    stated_employment,
)
from src.nlu.text import clauses, clean, fold
from src.policy.credit_policy import EmploymentCode

MAX_INCOME = Decimal(1_000_000)
MAX_DEPENDENTS = 20
# "Ganho 8" quase sempre é "8 mil". Abaixo disto, melhor perguntar.
MIN_PLAUSIBLE = Decimal(100)

Problem = Literal[
    "too_low", "too_high", "negative", "currency", "period", "hourly", "relative", "ambiguous"
]
FieldName = Literal["renda_mensal", "tipo_emprego", "despesas", "num_dependentes", "tem_dividas"]


@dataclass
class ProfileDraft:
    """O que foi possível extrair, e o que ficou faltando."""

    renda_mensal: Decimal | None = None
    tipo_emprego: EmploymentCode | None = None
    despesas: Decimal | None = None
    num_dependentes: int | None = None
    tem_dividas: bool | None = None
    # Campo citado mas não aproveitado, com o motivo: é o que permite perguntar "8 mil
    # reais ou 8 reais?" em vez de repetir a pergunta.
    problems: dict[str, Problem] = field(default_factory=dict)

    FIELDS = ("renda_mensal", "tipo_emprego", "despesas", "num_dependentes", "tem_dividas")

    @property
    def descartados(self) -> list[str]:
        return list(self.problems)

    def filled(self) -> list[str]:
        return [name for name in self.FIELDS if getattr(self, name) is not None]

    def missing(self) -> list[str]:
        return [name for name in self.FIELDS if getattr(self, name) is None]

    def overwrite(self, data: dict) -> list[str]:
        """Copia por cima e devolve os campos que já tinham valor e mudaram.

        É o caminho de "na verdade ganho 7 mil": o valor com rótulo vai para o campo dele,
        qualquer que seja a pergunta aberta.
        """
        corrected = [
            name for name in self.filled() if data.get(name) not in (None, getattr(self, name))
        ]
        data.update({name: getattr(self, name) for name in self.filled()})
        return corrected


# ------------------------------------------------------------------ rótulos

_Owner = Literal["income", "expense", "item"]
_LABELS = {
    code: re.compile(
        rf"(?<!\w)(?:(?P<income>{lexicon.INCOME_LABELS}|{words.income_labels})"
        rf"|(?P<expense>{lexicon.EXPENSE_LABELS})"
        rf"|(?P<item>{lexicon.EXPENSE_ITEMS}|{lexicon.PAYING_VERBS}))(?!\w)"
    )
    for code, words in lexicon.DIALECTS.items()
}
_CLAUSE_BREAK = re.compile(r"[;!?\n]|,(?!\d)|\.(?!\d)|(?<!\w)(?:mas|but|porem|however)(?!\w)")
# "8 mil de renda", "1200 com aluguel", "3k a month on rent"
_ATTACHED = re.compile(
    r"^\s*(?:(?:por|ao) mes|mensais|a month|per month|monthly)?\s*"
    r"(?:(?:de|of|in|on|com|for|no|na|em|para|is my|e a minha|e o meu|e meu|e minha)\s+)?"
    r"(?:(?:o|a|the|my|meu|minha|total)\s+)?$"
)
# Entre o rótulo e o valor cabe só enchimento, inclusive com vírgulas: "ganho, em média, 8 mil".
_PARENTHETICAL = re.compile(
    r"[\s,:]*(?:(?:em media|mais ou menos|on average|about|around|cerca de|uns|umas|e|is|de"
    r"|por mes|mensal|hoje|agora|now|currently)[\s,:]*)*$"
)
_JOINED = re.compile(r"\s+(?:e|and)\s+(?:(?:o|a|os|as|meu|minha|meus|minhas|my)\s+)?$")
# "não ganho 5 mil" e "I want to earn 10k" não dizem quanto a pessoa ganha.
_NEGATED_LABEL = re.compile(r"(?<!\w)(?:nao|not|\w+n't|nunca|never|to)\s+$")
# "Meu marido ganha 5 mil" não responde à renda de quem escreve. "Minha esposa falou que é 8 mil"
# responde: ela só está ditando.
_THEY_EARN = re.compile(
    r"(?<!\w)(?:ganham?|recebem?|tiram?|faturam?|gastam?|makes|earns|gets|spends)(?!\w)"
)
_FROM = re.compile(r"(?<!\w)(?:de|from)\s+$")
_ARROW = re.compile(r"\s*(?:para|pra|to|->|=>|→)\s*")
# "5 mil + 2 mil de bônus": somar ou não é uma pergunta sobre o bônus, não sobre a frase.
_EITHER = re.compile(r"\s*(?:ou|or|e|and|a|to|ate|-|\+|mais|plus)\s*")


@dataclass(frozen=True)
class _Label:
    owner: _Owner
    start: int
    end: int


@dataclass(frozen=True)
class _Owned:
    owner: _Owner | None
    amount: Amount
    unsettled: bool = False
    # Citado para ser negado, ou de outra pessoa: não responde nem à pergunta que está aberta.
    refused: bool = False


def _settle(folded: str, found: list[LocatedAmount]) -> list[tuple[LocatedAmount, int, bool]]:
    """Resolve pares antes de procurar o dono: (valor, onde procurar o rótulo, em dúvida).

    "de 4 mil para 6 mil", "5 mil, na verdade 7 mil" e "não é 5 mil, é 7 mil" valem o
    segundo, com o rótulo do primeiro. "5 ou 6 mil" fica em dúvida.
    """
    label = _LABELS[get_country().code]
    settled: list[tuple[LocatedAmount, int, bool]] = []
    for item in found:
        if settled:
            previous, anchor, _ = settled[-1]
            between = folded[previous.end : item.start]
            replaces = _ARROW.fullmatch(between) and _FROM.search(folded[: previous.start])
            corrects = (
                CORRECTION.search(between) or is_refused(folded, previous)
            ) and not label.search(between)
            if replaces or corrects:
                settled[-1] = (item, anchor, False)
                continue
            if _EITHER.fullmatch(between):
                settled[-1] = (previous, anchor, True)
                settled.append((item, anchor, True))
                continue
        settled.append((item, item.start, False))
    return settled


def _owner(
    folded: str, labels: list[_Label], start: int, end: int, floor: int, ceiling: int
) -> tuple[_Owner | None, int]:
    """A quem pertence o valor em [start, end), e até onde o texto dele vai.

    `floor` e `ceiling` são os limites dos valores vizinhos. Um rótulo depois do valor
    ("8 mil de renda") já foi usado: não pode batizar o próximo ("e 3 mil de gastos").
    """
    breaks = [match.end() for match in _CLAUSE_BREAK.finditer(folded, floor, start)]
    clause_start = max([floor, *breaks])

    after = next((label for label in labels if end <= label.start < ceiling), None)
    attached = after if after and _ATTACHED.match(folded[end : after.start]) else None

    before = [label for label in labels if floor <= label.start and label.end <= start]
    near = before[-1] if before else None
    if near and near.end < clause_start and not _PARENTHETICAL.match(folded[near.end : start]):
        near = None
    if near and _NEGATED_LABEL.search(folded[: near.start]):
        return None, end

    subject = folded[min(clause_start, near.start) if near else clause_start : start]
    if about_someone_else(clean(subject)):
        return None, attached.end if attached else end
    if near is None:
        return (attached.owner, attached.end) if attached else (None, end)
    if near.owner == "expense" and attached and attached.owner == "item":
        # "gasto 1200 com aluguel" é um item; "gasto 3 mil" é o total.
        return "item", attached.end
    return near.owner, end


def _denies_label(folded: str, labels: list[_Label], floor: int, start: int) -> bool:
    before = [label for label in labels if floor <= label.start and label.end <= start]
    return bool(before) and _NEGATED_LABEL.search(folded[: before[-1].start]) is not None


def _is_someone_elses(folded: str, floor: int, start: int) -> bool:
    breaks = [match.end() for match in _CLAUSE_BREAK.finditer(folded, floor, start)]
    before = clean(folded[max([floor, *breaks]) : start])
    return _THEY_EARN.search(before) is not None and about_someone_else(before)


def _assign(text: str) -> tuple[list[_Owned], bool]:
    """Cada valor com o seu dono, e se algum trecho tinha um número sem leitura."""
    folded = fold(text)
    result = scan(text)
    labels = [
        _Label(match.lastgroup, *match.span())  # type: ignore[arg-type]
        for match in _LABELS[get_country().code].finditer(folded)
    ]
    settled = _settle(folded, list(result.found))
    owned: list[_Owned] = []
    floor = 0
    for position, (item, anchor, unsettled) in enumerate(settled):
        ceiling = settled[position + 1][0].start if position + 1 < len(settled) else len(folded)
        shared_label = position > 0 and settled[position - 1][1] == anchor
        start = min(anchor, item.start)
        owner, used = (
            (owned[-1].owner, item.end)
            if shared_label and owned[-1].owner
            else _owner(folded, labels, start, item.end, min(floor, start), ceiling)
        )
        refused = is_refused(folded, item) or (
            owner is None
            and (
                _denies_label(folded, labels, floor, start)
                or _is_someone_elses(folded, min(floor, start), start)
            )
        )
        owned.append(
            _Owned(None if refused else owner, item.amount, unsettled, refused=refused)
        )
        # "minha renda e meu gasto é 5 mil": um número só não pode ser as duas coisas.
        before = [label for label in labels if floor <= label.start and label.end <= item.start]
        if len(before) >= 2 and before[-2].owner == "income" and before[-1].owner == "expense":
            if _JOINED.fullmatch(folded[before[-2].end : before[-1].start]):
                owned[-1] = _Owned("income", item.amount, unsettled)
                owned.append(_Owned("expense", item.amount, unsettled=True))
        floor = used
    return owned, result.unclear


# ------------------------------------------------------------------ valores mensais


def monthly_value(amount: Amount) -> Decimal | Problem:
    """Quanto o valor dá por mês, ou por que não dá para saber."""
    if amount.kind != "absolute":
        return "relative"
    if amount.currency not in (None, get_country().currency):
        return "currency"
    if amount.value < 0:
        return "negative"
    if amount.period in (None, "month"):
        return amount.value
    if amount.period == "hour":
        return "hourly"
    payments = lexicon.dialect().payments_a_year.get(amount.period)
    if payments is None:
        # Quantos dias por mês a pessoa trabalha não está na frase.
        return "period"
    return (amount.value * payments / 12).quantize(Decimal("0.01"), ROUND_HALF_UP)


def _single(amounts: list[_Owned], *, floor: Decimal) -> Decimal | Problem | None:
    if not amounts:
        return None
    if any(item.unsettled for item in amounts):
        return "ambiguous"
    values = {monthly_value(item.amount) for item in amounts}
    if len(values) > 1:
        return "ambiguous"
    return _plausible(values.pop(), floor)


def _plausible(value: Decimal | Problem, floor: Decimal) -> Decimal | Problem:
    if not isinstance(value, Decimal):
        return value
    if value > MAX_INCOME:
        return "too_high"
    return "too_low" if 0 < value < floor else value


def _expenses(owned: list[_Owned]) -> Decimal | Problem | None:
    """O total, se a pessoa disse um; senão, a soma dos itens ("aluguel 1200, luz 200")."""
    totals = [item for item in owned if item.owner == "expense"]
    if totals:
        named = totals[0].amount.currency is not None
        return _single(totals, floor=Decimal(0) if named else MIN_PLAUSIBLE)

    items = [item for item in owned if item.owner == "item"]
    if not items:
        return None
    if any(item.unsettled for item in items):
        return "ambiguous"
    monthly = [monthly_value(item.amount) for item in items]
    values = [value for value in monthly if isinstance(value, Decimal)]
    if len(values) < len(monthly):
        return next(value for value in monthly if not isinstance(value, Decimal))
    return _plausible(sum(values, Decimal(0)), Decimal(0))


_NO_INCOME = lexicon.alternatives(lexicon.NO_INCOME)
_NO_EXPENSES = lexicon.alternatives(lexicon.NO_EXPENSES)
_NOTHING = re.compile(rf"(?:{lexicon.NOTHING_ANSWER})")


def _keep(draft: ProfileDraft, name: str, value: Decimal | Problem | None) -> None:
    if isinstance(value, Decimal):
        setattr(draft, name, value)
    elif value is not None:
        draft.problems[name] = value


def _read(text: str) -> tuple[ProfileDraft, list[_Owned], bool]:
    """O rascunho, os valores com os seus donos e se sobrou um número ilegível."""
    draft = ProfileDraft()
    owned, unclear = _assign(text)
    parts = clauses(text)

    _keep(draft, "renda_mensal", _single([o for o in owned if o.owner == "income"], floor=MIN_PLAUSIBLE))
    _keep(draft, "despesas", _expenses(owned))
    for name, pattern in (("renda_mensal", _NO_INCOME), ("despesas", _NO_EXPENSES)):
        if getattr(draft, name) is None and any(pattern.search(clause) for clause in parts):
            draft.problems.pop(name, None)
            setattr(draft, name, Decimal(0))

    draft.tipo_emprego = stated_employment(text)
    draft.tem_dividas = debts_statement(text)
    # Onde a pergunta não existe, "I have two kids" não é resposta de nada, e não fica anotado.
    asks_dependents = "num_dependentes" in get_country().interview_fields
    dependents = count_dependents(text) if asks_dependents else None
    if dependents is not None and 0 <= dependents <= MAX_DEPENDENTS:
        draft.num_dependentes = dependents
    elif dependents is not None:
        draft.problems["num_dependentes"] = "too_high"

    return draft, owned, unclear


def extract_profile(text: str) -> ProfileDraft:
    """Lê o que der da frase. O que não for inequívoco fica como `None`."""
    return _read(text)[0]


def read_answer(asked: FieldName, text: str) -> ProfileDraft:
    """Lê a mensagem sabendo qual pergunta está aberta.

    Os valores com rótulo vão para o campo do rótulo; só o que sobra sem dono responde à
    pergunta. É o que separa "7 mil" (resposta) de "na verdade ganho 7 mil" (correção) na
    pergunta sobre despesas ou dependentes.
    """
    draft, owned, unclear = _read(text)
    loose = [item for item in owned if item.owner is None and not item.refused]
    total_was_named = any(item.owner == "expense" for item in owned)
    if asked == "despesas" and draft.despesas is not None and loose and not total_was_named:
        # "3 mil por mês e 1 mil de cartão": o total está na frase, sem rótulo, ao lado de
        # um item. Gravar só o item seria escolher o número errado calado.
        draft.despesas = None
        draft.problems[asked] = "ambiguous"
    # Os dependentes são relidos com a pergunta: "minha esposa e dois filhos" nomeia dois e
    # responde três.
    if asked != "num_dependentes" and (
        getattr(draft, asked) is not None or asked in draft.problems
    ):
        return draft

    if asked == "tipo_emprego":
        draft.tipo_emprego = extract_employment(text)
    elif asked == "num_dependentes":
        count = extract_dependents(text)
        if count is not None and 0 <= count <= MAX_DEPENDENTS:
            draft.num_dependentes = count
        elif count is not None:
            draft.problems[asked] = "negative" if count < 0 else "too_high"
    elif asked == "tem_dividas":
        draft.tem_dividas = extract_debts(text)
    elif loose or unclear:
        _keep(draft, asked, "ambiguous" if unclear else _single(loose, floor=MIN_PLAUSIBLE))
    else:
        nothing = any(_NOTHING.fullmatch(clause) for clause in clauses(text))
        if nothing or (asked == "renda_mensal" and draft.tipo_emprego == "DESEMPREGADO"):
            setattr(draft, asked, Decimal(0))
    return draft


def is_correction(text: str) -> bool:
    """A mensagem corrige algo dito antes ("na verdade", "errei", "I meant")."""
    return CORRECTION.search(fold(text)) is not None
