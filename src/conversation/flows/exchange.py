"""Cotação de moedas. É também o fluxo de referência: os outros seguem este formato.

A frase pode trazer tudo ("100 dólares em reais"), uma lista ("dólar e euro"), só uma moeda ou só o
assunto. O fluxo pergunta apenas o que falta. Depois de responder, a oferta "quer ver outra moeda?"
leva a última conta junto, e por isso "e em euro?" e "e se fossem 300?" têm resposta.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal

from src.agents.cambio import ExchangeAgent
from src.conversation.actions import ActionDesk, describe_action
from src.conversation.flow import Flow, Reply, Turn
from src.conversation.session import AgentType, Offer, Session, State
from src.country import get_country
from src.i18n import t
from src.nlu.amounts import extract_amount, find_amounts
from src.nlu.fields import CurrencyRequest, extract_currencies
from src.nlu.lexicon import BARE_PESO, dialect
from src.nlu.text import clean
from src.observability.trace import add_step
from src.services.decision_service import DecisionService
from src.utils import clock
from src.utils.exceptions import RateUnavailable
from src.utils.formatting import format_datetime_here, format_money

# A resposta a "peso de qual país?" costuma vir sem a palavra "peso".
_PESOS = ((re.compile(r"(?<!\w)argentin"), "ARS"), (re.compile(r"(?<!\w)(?:mexic|mejic)"), "MXN"))

# "200 canadian", "swiss", "aussie": em um câmbio já aberto o país basta para dizer a moeda. Sem isto
# o valor era lido e a moeda não, e a resposta vinha na moeda da pergunta anterior.
_COUNTRY = (
    ("CAD", r"canadian|canadenses?"), ("AUD", r"aussies?|australian|australianos?"), ("CHF", r"swiss|suicos?"),
    ("USD", r"american|americanos?"), ("GBP", r"british|english"), ("JPY", r"japanese|japones"),
    ("CNY", r"chinese|chines"), ("ARS", r"argentin(?:e|ian|a|o)s?"), ("MXN", r"mexican|mexicanos?"),
    ("BRL", r"brazilian|brasileir[oa]s?"),
)  # fmt: skip
_JUST_THE_COUNTRY = tuple(
    (code, re.compile(rf"(?:(?:and|e|what about|how about|in|em|to|the|o) )*(?:[\d.,]+ ?(?:k|mil)? )?(?:{name})(?: (?:ones?|please|por favor))?"))
    for code, name in _COUNTRY
)

# Só uma frase que continua a anterior herda a conta dela. "Cotação do dólar" é pergunta nova.
_CONTINUES = re.compile(
    r"(?:e|and|agora|now|mas|but|ou|or|em|in|para|pra|pro|to|into|so|then|que tal|what about|how about)(?!\w)"
)
# "E em euro?", "and in pounds?": muda só o destino da conta anterior. "E o euro?" muda a origem.
_NEW_TARGET = re.compile(r"(?:^| )(?:em|para|pra|pro|in|into|to) (?:(?:o|a|the) )?\w+(?: \w+)?$")

# "Quanto é isso em dólar?", logo depois do limite: o "isso" é o valor que acabou de ser dito, e a
# resposta era a cotação de um dólar.
_THAT_AMOUNT = re.compile(
    r"(?:(?:e|and|mas|but|so|ok|entao|please|por favor) )*(?:"
    r"(?:how much|what|qual|quanto|convert|converte|converta|converter|passa|muda|change|show me|me mostra|can you convert|(?:voce )?pode converter)(?: \w+){0,4} "
    r"(?:(?:that|this|it|isso|isto|(?:esse|este|o|meu|my|the) (?:valor|limite|credit limit|limit|amount))(?: \w+){0,3} )"
    r"|(?:that|this|it|isso|isto|(?:esse|este|o) valor|(?:o )?meu limite|my limit)(?: (?:is|e|da|fica|seria|would be|comes to))?(?: (?:quanto|how much|what))? "
    r"|(?:quanto (?:e|da|fica|seria) )?)"
    r"(?:in|to|into|em|para) (?:(?:us|american|canadian|australian|the|o|a) )?\w+(?: (?:dollars?|americanos?|reais|francos?|francs?|pounds?))?"
    r"(?: (?:(?:da|e|fica|seria) quanto|is how much|please|por favor|now|agora|hoje|today))*"
)
_MY_LIMIT = re.compile(r"(?<!\w)(?:meu limite|my (?:credit )?limit)(?!\w)")

# "Quero comprar dólar" recebia só a cotação, como se a compra viesse em seguida.
_BUYS_OR_SELLS = re.compile(
    r"(?<!\w)(?:(?:voces?|o banco) (?:\w+ )?(?:vende\w*|compra\w*|troca\w*)"
    r"|(?:quero|queria|posso|consigo|da para|tem como|gostaria de|preciso|onde|como)(?: eu)? (?:compr\w+|vend\w+)"
    r"|(?:do|can|could) you (?:sell|buy)|(?:want|like|need|can i|how (?:do|can) i|where can i)(?: to)? (?:buy|sell))(?!\w)"
)
_FORECAST = re.compile(
    r"(?<!\w)(?:(?:vai|vao|deve|pode|sera que) (?:\w+ )?(?:subir|sobe|cair|cai|baixar|baixa|aumentar)"
    r"|(?:melhor|vale a pena|compensa) (?:esperar|comprar)|previsao|tendencia"
    r"|(?:will|going to|gonna|should)(?: \w+){0,3} (?:rise|fall|drop|go up|go down|wait)|forecast|trend)(?!\w)"
)


_JUST_PESOS = re.compile(r"(?<!mexican )(?<!\w)pesos?(?!\w)(?! mexican)")


def _says_which_peso(text: str) -> str:
    """ "Pesos" foi lido como os mexicanos. Quem pensava em outro precisa saber."""
    read_as = dialect().bare_peso
    if read_as is None or read_as not in extract_currencies(text).codes:
        return ""
    return t("exchange.which_peso_read") if _JUST_PESOS.search(clean(text)) else ""


def _home() -> str:
    """A moeda da conta: a do outro lado de toda cotação em que o cliente só disse uma."""
    return get_country().currency


@dataclass(frozen=True)
class Pair:
    source: str
    target: str
    amount: Decimal | None = None


def _follow_up(text: str, asked: CurrencyRequest, last: Pair) -> Pair | None:
    """A conta anterior com a parte que o cliente trocou."""
    said = clean(text)
    if not asked.codes:
        only_amount = _bare_amount(text)
        return None if only_amount is None else replace(last, amount=only_amount)
    if not _CONTINUES.match(said):
        return None
    code = asked.codes[0]
    amount = asked.amount if asked.amount is not None else last.amount
    if asked.amount is None and _NEW_TARGET.search(said) and code != last.source:
        return replace(last, target=code)
    home = _home()
    if last.source == home:
        return replace(last, amount=amount) if code == home else Pair(home, code, amount)
    if code != home:
        return Pair(code, home, amount)
    # "What about $300?", depois do euro: o cifrão já disse que são dólares, e falta só a conta.
    turns_around = dialect().bare_dollar == home and asked.amount is not None
    return Pair(home, last.source, amount) if turns_around else None


def _bare_amount(text: str) -> Decimal | None:
    amount = extract_amount(text)
    if amount is None or amount.kind != "absolute" or amount.currency or amount.period:
        return None
    return amount.value


def _read_pairs(text: str, asked: CurrencyRequest, last: Pair | None = None) -> list[Pair]:
    """O que cotar. Vazio quando falta uma moeda.

    Duas moedas só são origem e destino quando a frase tem direção ("dólar para euro"). Juntas por
    "e" são duas perguntas, cada uma na moeda da conta.
    """
    home = _home()
    if asked.is_pair:
        source, target = asked.codes
        return [Pair(source, target, asked.amount)]
    foreign = [code for code in asked.codes if code != home]
    if len(foreign) > 1:
        amounts = {item.currency: item.value for item in find_amounts(text) if item.currency}
        return [Pair(code, home, amounts.get(code)) for code in foreign]
    if last and (pair := _follow_up(text, asked, last)):
        return [pair]
    return [Pair(foreign[0], home, asked.amount)] if foreign else []


class ExchangeFlow(Flow):
    name = "exchange"
    agent = AgentType.EXCHANGE
    intents = frozenset({"exchange_rate"})
    states = frozenset({State.EXCHANGE_FROM, State.EXCHANGE_TO})

    def __init__(self, rates: ExchangeAgent, decisions: DecisionService | None = None) -> None:
        self._rates = rates
        self._decisions = decisions or DecisionService()

    async def start(self, turn: Turn) -> Reply:
        asked = self._read(turn.text, by_country=turn.offer is not None)
        if asked.unsupported:
            return self._not_served(turn, asked.unsupported)
        if (that := await self._what_we_just_said(turn, asked)) is not None:
            return await self._quote([that], turn.session, note=t("exchange.estimate"))
        last = turn.offer.params.get("last") if turn.offer else None
        if pairs := _read_pairs(turn.text, asked, last):
            quote = await self._quote(pairs, turn.session, note=_says_which_peso(turn.text))
            note = self._what_we_do_not_do(turn.text)
            return replace(quote, text=f"{note}\n\n{quote.text}") if note else quote

        data = turn.session.flow_data(self.name)
        data["amount"] = asked.amount or _bare_amount(turn.text)
        state = State.EXCHANGE_TO if _home() in asked.codes else State.EXCHANGE_FROM
        return Reply.ask(self._question(state, data["amount"]), state)

    async def _what_we_just_said(self, turn: Turn, asked: CurrencyRequest) -> Pair | None:
        """O valor da última resposta, ou o limite de quem o cita pelo nome, convertido.

        Um número na frase é outra conta, e duas moedas também.
        """
        said, session, home = clean(turn.text), turn.session, _home()
        foreign = [code for code in asked.codes if code != home]
        if len(foreign) != 1 or asked.is_pair or find_amounts(turn.text):
            return None
        if _THAT_AMOUNT.fullmatch(said) is None:
            return None
        amount = session.amount
        if session.cpf is not None and _MY_LIMIT.search(said):
            amount = (await self._decisions.standing(session.cpf)).client.limite_atual
        return Pair(home, foreign[0], amount) if amount else None

    @staticmethod
    def _what_we_do_not_do(text: str) -> str | None:
        said = clean(text)
        if _FORECAST.search(said):
            return t("exchange.no_forecast")
        return t("exchange.not_sold") if _BUYS_OR_SELLS.search(said) else None

    async def glance(self, turn: Turn) -> str | None:
        asked = extract_currencies(turn.text)
        pairs = [] if asked.unsupported else _read_pairs(turn.text, asked)
        return (await self._read_rates(pairs))[0] if pairs else None

    async def handle(self, turn: Turn) -> Reply:
        session = turn.session
        data = session.flow_data(self.name)
        # "Qual meu limite em reais?" cita uma moeda e não responde à pergunta.
        if turn.rules.intent not in (None, *self.intents):
            return Reply.unclear(self.prompt(session).text)
        asked = self._read(turn.text, which_peso="which_peso" in data, by_country=True)
        if asked.unsupported:
            return self._not_served(turn, asked.unsupported)

        home = _home()
        if session.state is State.EXCHANGE_TO and asked.amount is None and not asked.is_pair:
            pairs = [Pair(home, code) for code in asked.codes if code != home]
        else:
            pairs = _read_pairs(turn.text, asked)
        if pairs:
            waiting = data.get("amount") if len(pairs) == 1 else None
            return await self._quote(
                [pair if pair.amount is not None else replace(pair, amount=waiting) for pair in pairs],
                session,
                note=_says_which_peso(turn.text),
            )

        if home in asked.codes and session.state is not State.EXCHANGE_TO:
            data["amount"] = asked.amount or data.get("amount")
            return Reply.ask(self._question(State.EXCHANGE_TO, data["amount"]), State.EXCHANGE_TO)
        if (amount := _bare_amount(turn.text)) is not None:
            data["amount"] = amount
            return self.prompt(session)
        return Reply.unclear(t("exchange.unknown_currency"))

    def prompt(self, session: Session) -> Reply:
        amount = session.flow_data(self.name).get("amount")
        return Reply(self._question(session.state, amount))

    def accepts(self, turn: Turn) -> bool:
        offer = turn.session.offer
        asked = self._read(turn.text, by_country=offer is not None)
        has_last = offer is not None and "last" in offer.params
        return bool(
            asked.codes
            or asked.unsupported
            or (has_last and _bare_amount(turn.text) is not None)
        )

    @staticmethod
    def _question(state: State, amount: Decimal | None) -> str:
        if state is not State.EXCHANGE_TO:
            return t("exchange.ask_currency")
        if amount is None:
            return t("exchange.ask_target")
        return t("exchange.ask_target_amount", amount=format_money(amount))

    @staticmethod
    def _read(text: str, *, which_peso: bool = False, by_country: bool = False) -> CurrencyRequest:
        asked = extract_currencies(text)
        if by_country and not (asked.codes or asked.unsupported or which_peso):
            said = clean(text)
            foreign = [each for each in _JUST_THE_COUNTRY if each[0] != _home()]
            named = [code for code, pattern in foreign if pattern.fullmatch(said)]
            if named:
                return replace(asked, codes=(named[0],), amount=_bare_amount(text))
        if which_peso and not asked.codes:
            named = [code for pattern, code in _PESOS if pattern.search(clean(text))]
            if len(named) == 1:
                return replace(asked, codes=(named[0],), unsupported=None)
        return asked

    def _not_served(self, turn: Turn, name: str) -> Reply:
        if name not in BARE_PESO:
            return Reply.ask(t("exchange.not_served"), State.EXCHANGE_FROM)
        data = turn.session.flow_data(self.name)
        data["which_peso"] = None
        # "100 pesos" já vem com moeda, só que ainda não se sabe qual.
        said = extract_amount(turn.text)
        data["amount"] = said.value if said and said.kind == "absolute" else data.get("amount")
        return Reply.ask(t("exchange.which_peso"), State.EXCHANGE_FROM)

    async def _quote(self, pairs: Sequence[Pair], session: Session, *, note: str = "") -> Reply:
        text, found = await self._read_rates(pairs)
        if found and note:
            text = f"{text}\n\n{note}"
        only = pairs[0] if len(pairs) == 1 else None
        amount = only.amount if only is not None and only.source == _home() else None
        card = ActionDesk.open_action(session)
        if card is not None:
            # Há uma confirmação esperando. "Quer ver outra moeda?" por cima dela roubaria o "sim".
            if card.type == "profile_update":
                # O resumo da entrevista tem a pergunta dele, que o motor oferece de volta.
                return Reply.done(text, amount=amount)
            confirm = t("action.confirm", summary=describe_action(card))
            return Reply.done(f"{text}\n\n{confirm}", action=card, amount=amount)
        if not found:
            return Reply.done(text, amount=session.amount)
        params = {"last": only} if only is not None else {}
        offer = Offer("exchange_rate", question=t("exchange.another"), params=params)
        return Reply.done(text, offer=offer, amount=amount)

    async def _read_rates(self, pairs: Sequence[Pair]) -> tuple[str, bool]:
        """O texto com as cotações e se alguma foi encontrada."""
        quotes: list[tuple[str, datetime]] = []
        missing: list[str] = []
        for pair in pairs:
            try:
                rate = await self._rates.get_rate(pair.source, pair.target, pair.amount)
            except RateUnavailable as exc:
                # Uma moeda sem cotação não esconde as outras da lista.
                missing.append(exc.message)
                add_step("tool", t("trace.exchange"), f"{pair.source}/{pair.target}", status="error")
                continue
            quotes.append((rate.message, rate.as_of))
            # A idade, e não a data: o trace esconde toda data, porque ela pode ser a de nascimento.
            age = int((clock.now_utc() - rate.as_of).total_seconds() // 3600)
            origin = t(f"trace.rate_{rate.source}", hours=max(age, 0))
            add_step("tool", t("trace.exchange"), f"{pair.source}/{pair.target}: {origin}")

        text = "\n\n".join([part for part in (self._published(quotes), *missing) if part])
        return text, bool(quotes)

    @staticmethod
    def _published(quotes: Sequence[tuple[str, datetime]]) -> str:
        """As cotações com a data de quem as publicou, dita uma vez quando é a mesma."""

        def stamp(moment: datetime) -> str:
            return t("exchange.published", timestamp=format_datetime_here(moment))

        moments = {moment for _, moment in quotes}
        if len(moments) == 1:
            lines = "\n".join(message for message, _ in quotes)
            return f"{lines}\n{stamp(moments.pop())}"
        return "\n\n".join(f"{message}\n{stamp(moment)}" for message, moment in quotes)
