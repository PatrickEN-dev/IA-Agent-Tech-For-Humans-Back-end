"""O que o cliente quis dizer durante a entrevista.

Três leituras que `src.nlu` não faz sozinho, porque dependem da pergunta que está aberta: a mensagem
responde a ela ou fala de outro assunto; é uma dúvida ("bruta ou líquida?", "isso baixa meu score?");
ou traz um valor que só vale depois de conferido. Uma dúvida recebia "não consegui identificar o
valor", ou derrubava a entrevista.
"""

import re
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from src.conversation.flow import Turn
from src.country import get_country
from src.nlu import lexicon
from src.nlu.amounts import find_amounts
from src.nlu.fields import only_names_a_debt
from src.nlu.profile import MIN_PLAUSIBLE, FieldName, ProfileDraft, monthly_value, read_answer
from src.nlu.rules import is_question
from src.nlu.text import clauses, clean

MONEY_FIELDS: tuple[FieldName, ...] = ("renda_mensal", "despesas")
# O sufixo de cada campo nas chaves dos catálogos.
TOPIC: dict[FieldName, str] = {
    "renda_mensal": "income",
    "tipo_emprego": "employment",
    "despesas": "expenses",
    "num_dependentes": "dependents",
    "tem_dividas": "debts",
}


def _words(pattern: str) -> re.Pattern[str]:
    return re.compile(rf"(?<!\w)(?:{pattern})(?!\w)")


_NAMED: dict[FieldName, re.Pattern[str]] = {
    "renda_mensal": _words(
        r"rendas?|salario|ganhos?|rendimentos?|brut[oa]|liquid[oa]"
        r"|income|salary|earnings|wages?|gross|net"
    ),
    "tipo_emprego": _words(
        r"trabalho|emprego|vinculo|profissao|ocupacao|clt|mei|autonom[oa]"
        r"|job|work|employment|occupation|self employed"
    ),
    "despesas": _words(r"despesas?|gastos?|custos?|expenses?|spending|costs?"),
    "num_dependentes": _words(
        r"dependentes?|filh[oa]s?|criancas?|dependents?|dependants?|kids?|child|children"
    ),
    "tem_dividas": _words(r"dividas?|emprestimos?|debts?|loans?"),
}
# "Correta" e "correct" sozinhos elogiam; só pedem conserto quando vêm como verbo.
_FIX = _words(
    r"corrig\w+|correcao|mud(?:ar|a|e|ei|ou)|alter\w+|troc\w+|arrum\w+|ajust\w+|refaz\w+|edit\w*"
    r"|errad[oa]s?|errei|erro|incorret[oa]s?|wrong|fix|chang\w+|mistake|incorrect|redo|update"
    r"|correct (?:the|my|it|that)|not right"
)

_REFUSES_TO_SAY = _words(
    r"prefiro nao|nao quero (?:dizer|informar|falar|responder|contar|passar)|posso pular|pular|pula"
    r"|rather not|prefer not|do not want to (?:say|answer|tell|share)|skip"
)
_QUESTIONS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "score",
        re.compile(
            r"(?<!\w)(?:vai|pode|posso|will|can|could|would|does|do|may|might|isso|this)(?!\w)"
            r"(?=.*(?<!\w)(?:scores?|pontuacao)(?!\w))"
            r"(?=.*(?<!\w)(?:baix\w+|abaix\w+|ca[ií]\w*|diminu\w+|pior\w+|prejudic\w+|afet\w+|mud\w+"
            r"|sub\w+|aument\w+|melhor\w+|lower\w*|drop\w*|down|hurt\w*|decreas\w+|reduc\w+|affect\w*"
            r"|chang\w+|rais\w+|improv\w+|up)(?!\w))"
        ),
    ),
    (
        "limit",
        re.compile(
            r"(?<!\w)(?:isso|isto|entrevista|respostas?|this|that|it|interview|answers?)(?!\w)"
            r"(?: \w+){0,3} (?:aument\w+|sob\w+|sub\w+|mud\w+|baix\w+|diminu\w+|rais\w+|increas\w+"
            r"|chang\w+|affect\w*|lower\w*)(?: \w+){0,2} (?:limites?|limits?)(?!\w)"
        ),
    ),
    (
        "duration",
        _words(
            r"quanto tempo|demora\w*|falta muito|quantas perguntas|e rapid[oa]"
            r"|how long|how many (?:more )?questions|(?:will|does) (?:it|this) take|is (?:it|this) quick"
        ),
    ),
    (
        "proof",
        _words(
            r"comprovantes?|comprovar|comprovacao|holerites?|contracheques?|documentos?"
            r"|proof|payslips?|pay stubs?|paperwork|documents?|verify"
        ),
    ),
    (
        "why",
        re.compile(
            r"(?<!\w)(?:(?:por ?que|pq|(?:pra|para) que|why)(?!\w)"
            r"(?=.*(?<!\w)(?:precisa\w*|perguntando|perguntam?|saber|importa|necessari[oa]|serve"
            r"|need|ask\w*|matters?|know|necessary)(?!\w))"
            r"|what (?:is|do you|are) .*for$"
            r"|^(?:(?:mas|e|ue|but|and) )?(?:por ?que|pq|(?:pra|para) que|why|what for)(?: isso| that)?$)"
        ),
    ),
)
# "Conta cachorro?", "bruta ou líquida?", "does a mortgage count?": o que entra na resposta. O
# lookbehind separa o verbo do substantivo de "o saldo da conta".
_WHAT_COUNTS = _words(
    r"(?<!\bda )(?<!\bna )(?<!\bminha )(?<!\buma )(?<!\ba )conta|contam|entram?|inclui|incluir"
    r"|considera\w*|significa|como assim|brut[oa]|liquid[oa]"
    r"|counts?|includes?|gross|net|what do you mean"
    # "Is my car loan a debt?", "fatura do cartão é dívida?"
    r"|(?:is|are)(?: \w+){1,4} (?:a |considered )?debts?|(?:e|sao|seria|vira) (?:uma )?dividas?"
)
# "O que é MEI?", "quem é dependente?": só com o assunto na frase. "Que horas são?" não é daqui.
_WHAT_IS = _words(r"o que|quem|qual|quais|what|who|which")
# "Só o cartão de crédito" não diz se a fatura está em dia. É a diferença entre dever e não dever.
_A_CARD = re.compile(
    r"(?:so |apenas |just |only )?(?:(?:o|a|meu|minha|my|the) )?(?:(?:fatura|parcelas?) (?:do|da|no) )?"
    r"(?:cartao(?: de credito)?|(?:credit )?cards?(?: bills?)?)(?: parcelado)?"
)
# Assuntos com resposta própria em outro fluxo, mesmo quando perguntam "por quê" ou "quanto tempo".
_ELSEWHERE = frozenset(
    {
        "explain_decision",
        "request_status",
        "decrease_limit",
        "exchange_rate",
        "my_data",
        "human_handoff",
        "urgent_security",
    }
)
_ASKS_FOR = _words(
    r"quero|queria|gostaria|preciso|pode|poderia|como|want|need|would like|can you|could you|how"
)
_RATE = _words(r"cambio|cotac\w+|convert\w+|conversao|exchange|rates?")

_PIECE = re.compile(r"(?<=[.?!;,\n])\s+")


def statements(text: str) -> str:
    """A mensagem sem as perguntas: "o que é MEI?" não declara um MEI."""
    if not is_question(text):
        return text
    kept = [
        piece
        for piece in _PIECE.split(text)
        if not piece.rstrip().endswith("?") and not is_question(piece)
    ]
    return " ".join(kept)


def question_about(text: str, asked: FieldName | None, intent: str | None) -> str | None:
    """Qual texto de `interview.about` responde à dúvida do cliente, ou `None` se não há dúvida."""
    if intent in _ELSEWHERE:
        return None
    said = clean(text)
    if _REFUSES_TO_SAY.search(said):
        return "skip"
    if asked == "tem_dividas" and (_A_CARD.fullmatch(said) or only_names_a_debt(text)):
        return TOPIC[asked]
    if "?" not in text and not is_question(text):
        return None
    for topic, pattern in _QUESTIONS:
        if pattern.search(said):
            return topic
    named = fields_named(text)
    if not (_WHAT_COUNTS.search(said) or (named and _WHAT_IS.search(said))):
        return None
    # A pergunta pode citar outro campo; sem citar nenhum, é sobre o que está sendo perguntado.
    about = asked if asked in named or not named else named[0]
    return TOPIC[about] if about else None


# "Isso vai me prejudicar?", dito antes de começar, teme pelo score.
_COULD_HURT = _words(r"prejudic\w+|piorar?|risco|hurt\w*|make (?:it|things) worse|harm\w*|risk\w*")

_NEEDS_PROOF = _words(
    r"(?:precisa|preciso|tem que|tenho que|exige\w*|pede\w*)(?: \w+){0,3} (?:comprovantes?|comprovar|holerites?|documentos?)"
    r"|(?:do i|will i) need(?: \w+){0,3} (?:proof|payslips?|documents?)"
)


def question_about_offer(text: str, intent: str | None) -> str | None:
    """A dúvida de quem ainda decide se faz a entrevista.

    O "por quê?" fica de fora: depois de uma recusa ele pergunta da recusa, e não da oferta.
    """
    said = clean(text)
    if _NEEDS_PROOF.search(said):
        # As regras leem "comprovante" como o de um pagamento.
        return "proof"
    if intent not in (None, "interview") or not ("?" in text or is_question(text)):
        return None
    if _COULD_HURT.search(said):
        return "score"
    asked = (topic for topic, pattern in _QUESTIONS if topic != "why" and pattern.search(said))
    return next(asked, None)


# "$4,500", sem o R e sem o US. Aqui o cifrão é lido como real, e quem pensa em dólar precisa saber.
_BARE_DOLLAR_SIGN = re.compile(r"(?<![A-Za-z])\$ ?\d|\d ?\$(?!\w)")


def reads_dollars_as_reais(text: str) -> bool:
    return lexicon.dialect().bare_dollar is None and _BARE_DOLLAR_SIGN.search(text) is not None


def questions() -> tuple[FieldName, ...]:
    """As perguntas desta conta, na ordem. A americana não tem a dos dependentes."""
    return get_country().interview_fields


def fields_named(text: str) -> tuple[FieldName, ...]:
    said = clean(text)
    return tuple(name for name in questions() if _NAMED[name].search(said))


def wants_to_fix(text: str) -> bool:
    return _FIX.search(clean(text)) is not None


def asks_for_something(text: str) -> bool:
    """ "Quero um empréstimo" pede; "um empréstimo" responde a "você tem dívidas?"."""
    return _ASKS_FOR.search(clean(text)) is not None


def asks_for_a_rate(text: str) -> bool:
    """ "Cotação de 100 dólares" muda de assunto; "3 mil dólares" responde na moeda errada."""
    return _RATE.search(clean(text)) is not None


# "Salva" e "save it" repetem o verbo do próprio resumo.
_SAVE = r"(?:grav(?:a|e|ar)|salv(?:a|e|ar)|save)"
_SAVES = re.compile(
    rf"(?:(?:pode|please|sim|yes) )?{_SAVE}(?: (?:it|this|isso|ai|tudo))?(?: (?:please|por favor))?"
)
# "Salva nada" recusa sem dizer "não" antes do verbo.
_KEEPS_OUT = re.compile(
    rf"(?:nao (?:quero |precisa |pode |e para )?|(?:i )?do not (?:want to )?){_SAVE}"
    rf"(?: (?:it|this|isso|ai|tudo|nada|anything))?|{_SAVE} (?:nada|nothing)(?: nao)?"
)
# Uma frase maior do que isto costuma trazer uma ressalva junto do "sim".
_MAX_YES_WORDS = 5


@dataclass(frozen=True)
class Guess:
    """Um valor que a frase sugere sem dizer: "8" por 8 mil, ou um salário anual.

    Fica à espera de um "sim". Se o cliente negar e repetir o número, vale o que ele disse.
    """

    field: FieldName
    said: Decimal
    value: Decimal
    yearly: bool = False
    refused: bool = False
    # O valor da pergunta, quando não é o que foi escrito: "62" vira "62 mil por ano".
    shown: Decimal | None = None
    # O que um "não" quer dizer, quando ele também responde: 62 mil são de um ano ou de um mês.
    otherwise: Decimal | None = None


_PER_MONTH = _words(r"(?:per|a|each|every|by the) month|monthly|(?:por|ao) mes|mensa(?:l|is)")
_PER_YEAR = _words(r"(?:per|a|each|every|by the) year|yearly|annual(?:ly)?|(?:por|ao) ano|anua(?:l|is)")


def settle_guess(guess: Guess, turn: Turn) -> Decimal | None:
    """O valor que a mensagem confirma, se ela responde à dúvida em aberto."""
    if guess.refused:
        return None
    if turn.control == "yes":
        return guess.value
    if guess.otherwise is None or find_amounts(turn.text):
        return None
    said = clean(turn.text)
    if turn.control == "no" or _PER_MONTH.search(said):
        return guess.otherwise
    return guess.value if _PER_YEAR.search(said) else None


def is_about_something_else(turn: Turn, asked: FieldName, answer: ProfileDraft) -> bool:
    """O número solto é de outro assunto? "Quero 10 mil de limite" não responde à renda."""
    intent = turn.rules.intent
    if intent in (None, "interview", "confirm", "greeting", "thanks"):
        return False
    if intent == "reject":
        return turn.rules.negated is not None
    if intent == "exchange_rate":
        return asks_for_a_rate(turn.text)
    if asked == "tem_dividas":
        # "Um empréstimo" e "o cartão de crédito" respondem com o nome de outro serviço.
        return answer.tem_dividas is not True
    if asked == "despesas" and intent == "unsupported_service":
        return asks_for_something(turn.text)
    return True


def may_be_a_fix(turn: Turn) -> bool:
    """ "Quero mudar meu limite" também tem verbo de conserto, e não é sobre as respostas."""
    return turn.rules.intent in (None, "interview", "reject") and not turn.rules.negated


def to_fix(turn: Turn, asked: FieldName | None, data: dict) -> tuple[FieldName, ...]:
    """Os campos que o cliente quer refazer sem ter dito o valor novo."""
    # No resumo basta citar o campo: "a renda" responde a "o que está errado?".
    if not may_be_a_fix(turn) or (asked is not None and not wants_to_fix(turn.text)):
        return ()
    return tuple(name for name in fields_named(turn.text) if data.get(name) is not None)


def read_fix(text: str) -> ProfileDraft:
    """ "Tudo certo, menos os filhos, são 2": o campo e o valor, separados por uma vírgula.

    A dívida fica de fora: "a dívida" aponta a linha errada do resumo, e não diz que ela existe.
    """
    named = fields_named(text)
    if len(named) != 1 or named[0] == "tem_dividas":
        return ProfileDraft()
    return read_answer(named[0], text)


def _a_twelfth(value: Decimal) -> Decimal:
    return (value / 12).quantize(Decimal("0.01"), ROUND_HALF_UP)


def find_doubt(heard: ProfileDraft, text: str, pending: Guess | None) -> Guess | None:
    """Tira do rascunho o valor que precisa ser conferido com o cliente."""
    amounts = [item for item in find_amounts(text) if item.kind == "absolute" and item.value > 0]
    says_by_year = lexicon.dialect().yearly_from
    for name in MONEY_FIELDS:
        value = getattr(heard, name)
        yearly_from = says_by_year if name == "renda_mensal" else None
        for item in amounts:
            monthly = _a_twelfth(item.value)
            if says_by_year is None and item.period == "year" and value == monthly:
                # Dividir por 12 ignora férias e 13º. É o cliente quem sabe se dá isso por mês.
                setattr(heard, name, None)
                return Guess(name, item.value, monthly, yearly=True)
            if yearly_from and item.period is None and value == item.value >= yearly_from:
                setattr(heard, name, None)
                return Guess(name, item.value, monthly, yearly=True, otherwise=item.value)
        if heard.problems.get(name) == "too_low":
            low = {item.value for item in amounts if item.value < MIN_PLAUSIBLE}
            if len(low) != 1:
                continue
            said = low.pop()
            del heard.problems[name]
            if pending and pending.refused and (pending.field, pending.said) == (name, said):
                setattr(heard, name, said)
                continue
            thousands = said * 1000
            if yearly_from and thousands >= yearly_from:
                return Guess(name, said, _a_twelfth(thousands), yearly=True, shown=thousands)
            return Guess(name, said, thousands)
    return None


def summed_up(heard: ProfileDraft, text: str) -> Decimal | None:
    """A renda por mês de quem a disse em outro período. A conta foi nossa, então ela é mostrada."""
    periods = [item for item in find_amounts(text) if item.period not in (None, "month")]
    income = heard.renda_mensal
    return income if income and income in map(monthly_value, periods) else None


def settle_work(data: dict) -> None:
    """ "Não trabalho" tem dois códigos, e é a renda declarada que diz qual vale: com ou sem outra renda."""
    income = data.get("renda_mensal")
    if income is not None and data.get("tipo_emprego") in ("OTHER_INCOME", "NO_INCOME"):
        data["tipo_emprego"] = "OTHER_INCOME" if income else "NO_INCOME"


def approves(turn: Turn) -> bool:
    """Um "sim" ao resumo. "Ok" basta: a pergunta acabou de ser "posso gravar?"."""
    if turn.explicit_yes:
        return True
    if turn.sent_unaware or "?" in turn.text:
        return False
    return _SAVES.fullmatch(clean(turn.text)) is not None or (
        turn.plain_yes
        and len(clauses(turn.text)) <= 1
        and len(turn.text.split()) <= _MAX_YES_WORDS
    )


def refuses_to_save(text: str) -> bool:
    """ "Não quero gravar" desiste. Só "não" pode querer dizer que um valor está errado."""
    return _KEEPS_OUT.fullmatch(clean(text)) is not None


def missing(data: dict) -> list[FieldName]:
    return [name for name in questions() if data.get(name) is None]
