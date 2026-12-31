"""Limite de crédito: consultar, aumentar e reduzir.

O fluxo lê o valor, pergunta à política o que ela responderia e só então fala. Aprovação e análise
humana viram uma proposta, que o cliente confirma. Uma recusa certa, ou um valor que ele já tem, é
explicada na hora: pedir "confirma?" para depois negar faria a pessoa perder tempo.

Um número na frase não é um pedido. Pergunta, recusa, conta do passado e valor de outra pessoa
nunca abrem proposta.
"""

import re
from dataclasses import dataclass
from decimal import Decimal
from itertools import pairwise

from src.agents.credito import describe_denial_with_card, describe_increase, what_happens
from src.conversation.actions import (
    ActionDesk,
    ProposedAction,
    Settled,
    describe_action,
    describe_decision,
)
from src.conversation.flow import Flow, Reply, Turn
from src.conversation.flows.credit_offers import (
    counter_offer,
    describe_waiting,
    interview_offer,
    review_offer,
    withdraw_offer,
)
from src.conversation.flows.support import asks_if_the_score_moves
from src.conversation.session import AgentType, Offer, Session, State
from src.country import get_country
from src.i18n import t
from src.models.domain import Decision
from src.models.money import CENT, MAX_MONEY
from src.nlu import lexicon
from src.nlu.amounts import Amount, extract_amount, scan
from src.nlu.rules import is_for_someone_else, is_negated, is_question, only_mentions_a_change
from src.nlu.text import clauses, clean
from src.observability.trace import add_step
from src.services.decision_service import (
    CreditStanding,
    DecisionResult,
    DecisionService,
    find_protocol,
    requested_amount,
)
from src.services.insights import is_stretched
from src.utils.formatting import format_money

# "Quero 5" costuma ser "5 mil". Abaixo disto, sem dizer a moeda, perguntamos em vez de supor.
_LEAST_PLAUSIBLE = Decimal("100")
# A última pergunta já trouxe um valor, então um "sim" tem o que aceitar.
_SUGGESTED = "suggested"

# O valor conta algo ("devo 12 mil", "12 mil de salário", "12 mil é muito") em vez de pedir.
_FACT_BEFORE = re.compile(
    r"(?<!\w)(?:tenho|tinha|era|eram|gastei|usei|paguei|devo|devendo|ganho|recebo|ganhei|custa"
    r"|custou|sobrou|parcelas?|renda|salario|dividas?|aluguel"
    r"|i have|i had|was|were|spent|used|owe|i earn|i make|costs?|installments?|rent|debts?"
    r"|salary|income)(?!\w)"
)
_FACT_AFTER = re.compile(
    r" ?(?:de (?:renda|salario|aluguel|dividas?|parcelas?)|(?:in|of) (?:rent|debts?|income|salary)"
    r"|(?:e|seria|is|would be) (?:muito|demais|too|a lot))(?!\w)"
)
# Imagina, reclama ou conta: "se você aumentar para 9 mil eu cancelo", "I heard you raise limits to
# 9000". "Se puder, aumenta" e "if you can raise it" pedem, e por isso o verbo vem logo depois de quem
# o faria. Um valor acima do teto vira recusa registrada sem passar pelo cartão, então ler isto como
# pedido deixava no histórico uma negativa que ninguém pediu.
_NOT_ASKING = re.compile(
    r"(?<!\w)(?:"
    r"(?:se|caso|if|when|quando) (?:voces?|o banco|eles|me|you|they|the bank) (?:me )?"
    rf"(?:(?:{lexicon.RAISE_VERBS}|{lexicon.CHANGE_VERBS})|aument\w+|sub\w+|der(?:em)?|give|raised?)"
    r"|you people|(?:do|does|did|has|have)(?: (?:most|other|your|many|all))?"
    r" (?:people|customers|clients|others|folks|most|everyone|everybody|anyone|anybody)"
    r"|(?:most|many|other|some) (?:people|customers|clients)"
    r"|(?:people|customers|clients) (?:usually|normally|generally|often|typically|tend)"
    r"|keeps? (?:trying|offering|asking)"
    r"|voces (?:vivem|ficam|so sabem)|nao aguento|(?:tired|sick) of|cansad[oa] de"
    r"|vizinh[oa]|colegas?|neighbou?r|coworker|colleague"
    # Dinheiro guardado não é limite: "separa 500 pra mim".
    r"|(?:put|set)(?: \w+){1,3} aside|sav(?:e|ing) up|(?:separ|guard|poup)(?:a|ar|e|ei)"
    r"|i (?:heard|read)|ouvi (?:dizer|falar)|(?:me )?(?:disseram|contaram)"
    r"|imagin\w+|suppose|e se|what if|se eu pedi\w+|if i (?:ask|asked|requested)"
    r"|(?:ontem|yesterday)(?: \w+){0,3} (?:pedi|asked|requested)"
    r"|(?:pedi|asked|requested)(?: \w+){0,5} (?:ontem|yesterday|(?:mes|ano) passado|semana passada"
    r"|last (?:week|month|year)))(?!\w)"
)
_ASKS = lexicon.alternatives(f"{lexicon.WISH_VERBS}|{lexicon.RAISE_VERBS}|{lexicon.LOWER_VERBS}")
_LOWERS = lexicon.alternatives(lexicon.LOWER_VERBS)
# "Volta para 8 mil" não diz se sobe ou desce: quem diz é o limite de hoje.
_BACK_TO = lexicon.alternatives(r"volt(?:a|e|ar)|(?:put|bring|go|get|set|move)(?: \w+){0,3} back")
_MAXIMUM = re.compile(
    r"(?<!\w)(?:maximo|teto|o maior (?:valor|limite)|o que (?:der|voce puder)"
    r"|max|maximum|highest|the ceiling|as (?:much|high) as)(?!\w)"
)
_UNDO = re.compile(
    r"(?<!\w)(?:cancel\w*|desfa\w*|revert\w*|anterior|antig[oa]|antes|original"
    r"|undo|reverse|take back|previous|old|former|restore)(?!\w)"
)
_PUT_BACK = re.compile(
    r"(?:put|change|set|bring|move) it back|(?:volta|voltar|deixa) (?:como|ao que|para o que) (?:era|estava)"
)
# "Desfazer" diz o que quer, e só o limite se desfaz aqui. A resposta a uma mudança ensina a palavra, e ela
# precisa valer também depois de uma cotação no meio.
_SAYS_UNDO = (
    r"(?:(?:quero|queria|posso|pode|da pra|i want to|i d like to|i would like to|can i|can you|could you|please|por favor|actually|wait|na verdade) )*"
    r"(?:desfazer|desfaz|desfaca|reverter|reverte|undo|reverse|revert)"
    r"(?: (?:isso|esse|essa|este|esta|o|a|it|this|that|the))?"
    r"(?: (?:aumento|reducao|mudanca|alteracao|increase|decrease|reduction|change))?"
    r"(?: (?:por favor|please))?"
)
_ONLY_SAYS_UNDO = re.compile(_SAYS_UNDO)
# Sozinhos, "me arrependi" e "volta como era" só têm assunto logo depois de uma mudança de limite.
_JUST_UNDO = re.compile(
    r"(?:(?:wait|espera|actually|na verdade|nao|no|ah|nah|oops|sorry|eu|quero|queria|pode|da para|i want to|please) )*(?:me arrependi(?: disso)?|i regret (?:it|that)"
    r"|(?:i )?did not mean (?:to do )?(?:that|it|to)|(?:that|it) was (?:a|my) mistake|i made a mistake"
    r"|(?:(?:can|could) (?:you|we) )?(?:please )?(?:put|change|set|bring|move) it back"
    r"|(?:volta|voltar|deixa) (?:como|ao que|para o que) (?:era|estava)(?: antes)?)(?: (?:please|now|por favor))?"
    rf"|{_SAYS_UNDO}"
)
# "Quanto você libera?": a política sabe responder, e as regras gerais não leem como pedido.
_HOW_MUCH = re.compile(
    r"(?<!\w)(?:quanto (?:(?:que )?(?:voce|voces|o banco|eu|da pra) )?"
    r"(?:libera\w*|aprova\w*|posso pedir|consigo pedir|pedir)"
    r"|(?:posso pedir|consigo|voces liberam|libera\w*) quanto"
    r"|how much (?:can|could|would|will|do) (?:i|you) (?:ask|request|approve|give|offer|lend|get)"
    r"|(?:maximo|maior limite) (?:que )?(?:voce|voces|eu|posso|consigo|da pra)"
    r"|(?:most|maximum|highest limit) (?:that )?(?:you|i) (?:can|could))(?!\w)"
)
# Frases curtas que só têm assunto quando a conversa já era sobre o limite.
_HOW_MUCH_THEN = re.compile(
    r"(?:(?:e|mas|entao) )*quanto (?:que )?(?:da|pode|posso|consigo|voces dao|voces podem dar)"
    r"(?: (?:pedir|ter|aumentar|entao|ai|para mim))*"
)
_A_BIT_MORE = re.compile(
    r"(?:(?:eu|i|queria|quero|gostaria de|want|need|would like|would|like|me da|da|so|just"
    r"|(?:can|could) you|please|make it|go|da para|pode|consegue|ser|colocar|deixar) )*(?:um |a )?"
    r"(?:mais(?: (?:um )?(?:pouco|pouquinho|bocado|bocadinho|tanto))?|(?:pouco|pouquinho|bocado) mais|maior"
    r"|(?:little |bit |little bit |lot )?(?:more|higher))(?: (?:por favor|please))?"
)
# "Quero reduzir", sem dizer o quê. Aqui só o limite se reduz.
_JUST_LOWER = re.compile(
    r"(?:(?:eu|i|nao|no|quero|queria|prefiro|posso|pode|da para|want to|can i|can you|please) )*"
    r"(?:reduzir|reduz|diminuir|diminui|abaixar|baixar|lower|reduce)"
    r"(?: (?:isso|ele|um pouco|o valor|it|a bit|por favor|please))*"
)
_WHAT_IS_IT_NOW = re.compile(
    r"(?:(?:e|and|so|entao|agora|mas) )*(?:quanto (?:que )?(?:ficou|esta|e)|(?:what|how much) is it)"
    r"(?: (?:agora|hoje|now|today))?"
)
# Em inglês a mesma palavra pede e nomeia. Sozinha, só pode ser o pedido, como "aumento".
_JUST_INCREASE = re.compile(r"(?:(?:an?|limit|please) )*(?:increase|raise|higher limit)(?: please)?")
# Quem reclama das ofertas não pode receber mais uma como resposta.
_STOP_OFFERING = re.compile(
    r"(?<!\w)(?:(?:para|pare|parem|chega) (?:\w+ ){0,3}(?:ofere\w+|ofertas?|insist\w+)"
    r"|nao aguento mais(?: \w+){0,4} (?:ofertas?|ofere\w+|limite|credito)"
    r"|(?:stop|quit|enough) (?:\w+ ){0,3}(?:offer\w*|spam\w*|push\w*|sell\w*|bother\w*)"
    r"|(?:sick|tired) of (?:\w+ ){0,4}(?:offers?|credit|limit)"
    r"|you (?:\w+ )?keep (?:trying|offering|pushing|raising)"
    r"|voces? (?:\w+ )?(?:fica|ficam|vive|vivem) (?:tentando|oferecendo|empurrando|querendo))(?!\w)"
)
_A_LIMIT = re.compile(r"(?<!\w)(?:limites?|limits?)(?!\w)")
# "E se eu pedir 10 mil?", "vocês aprovam 10 mil?": perguntam o resultado antes de pedir.
_WHAT_IF = re.compile(
    r"(?<!\w)(?:se eu (?:pedir|pedisse|quiser|quisesse|aumentar|aumentasse|subir|subisse)"
    r"|(?:voces? |o banco )(?:aprova\w*|libera\w*|aceita\w*)|(?:passa|passaria|seria aprovad[oa])"
    r"|if i (?:ask\w*|request\w*|want\w*|go|went|raise\w*)"
    r"|chances? (?:of|for|to|that)|(?:reckon|think) (?:i|you) (?:could|can|would|will|might)"
    r"|(?:do|would|will|could) i qualify|eligible for|likely to (?:get|be)"
    r"|(?:would|will|do) (?:you|they|the bank) (?:approve|accept|allow)|would \w+ (?:be approved|pass|go through))(?!\w)"
)
_SCORE = re.compile(r"(?<!\w)(?:scores?|pontuacao)(?!\w)")
_HALF = re.compile(r"(?<!\w)(?:metade|half)(?!\w)")
_DOUBLE = re.compile(r"(?<!\w)(?:dobro|dobrar|dobra|double|twice)(?!\w)")
# Com até tantas palavras, um valor sem verbo ("20 mil", "20000 reais") é um pedido.
_BARE_AMOUNT_WORDS = 4
_LIMIT_CHANGES = frozenset({"request_increase", "decrease_limit"})
# Logo depois destes, "desfazer" pode ser a entrevista ou o caso que a pessoa abriu.
_HAS_ITS_OWN_UNDO = frozenset(
    {"interview", "human_handoff", "support_status", "close_case", "urgent_security"}
)
# Ofertas que um valor não responde. "Quero 20 mil", com uma delas em aberto, é outro assunto.
_OFFERS_WITHOUT_AN_AMOUNT = frozenset(
    {"human_handoff", "close_case", "request_review", "withdraw_request", "my_data"}
)
_WHEN_WE_TALKED_CREDIT = frozenset(
    {"credit_limit", "request_increase", "decrease_limit", "explain_decision", "request_status",
     "score_info", "interview", "amount_only"}
)  # fmt: skip


@dataclass(frozen=True)
class Wanted:
    """O limite que a frase pede, ou a pergunta que falta para saber qual é."""

    amount: Decimal | None = None
    ask: str | None = None


def asks_for_something(text: str) -> bool:
    """A frase pede, em vez de perguntar, recusar, contar ou falar do limite de outra pessoa."""
    return not (
        is_question(text)
        or is_negated(text)
        or is_for_someone_else(text)
        # "O anúncio dizia limite de 8 mil": o valor está ali, e ninguém o pediu.
        or only_mentions_a_change(text)
        or _NOT_ASKING.search(clean(text))
        # O "2026" de um protocolo não é um valor.
        or find_protocol(text)
        or _only_states_facts(text)
    )


def _asks_less(text: str, amount: Decimal, current: Decimal) -> bool:
    """ "Reduz para 3 mil", "2 mil a menos" e "volta para o que era" descem o limite."""
    if amount < current and _BACK_TO.search(clean(text)):
        return True
    return any(
        any(item.amount.kind != "absolute" and item.amount.value < 0 for item in found)
        or _LOWERS.search(clause)
        for clause in clauses(text)
        if (found := scan(clause).found)
    )


def _answers_what_was_paused(turn: Turn) -> bool:
    """ "60 mil", e mais nada, logo depois de "quer voltar para a entrevista?".

    Deve ser a renda que faltava. Lido como pedido, virava uma recusa registrada.
    """
    paused, offer = turn.session.paused, turn.session.offer
    if paused is None or offer is None or offer.intent != paused.intent:
        return False
    said = clean(turn.text)
    return any(clean(item.amount.text) == said for item in scan(turn.text).found)


def _only_states_facts(text: str) -> bool:
    """Todo valor da frase é um dado do cliente. Em "ganho 9 mil, quero 12 mil" um deles não é."""
    with_amount = [clause for clause in clauses(text) if scan(clause).found]
    return bool(with_amount) and all(_states_a_fact(clause) for clause in with_amount)


def _states_a_fact(clause: str) -> bool:
    amounts = scan(clause).found
    # "Tenho 5 mil e quero 8 mil": o primeiro conta, o segundo pede.
    if any(_ASKS.search(clause[one.end : other.start]) for one, other in pairwise(amounts)):
        return False
    before = clause[: amounts[0].start]
    fact = _FACT_BEFORE.search(before)
    if fact is not None and _ASKS.search(before[fact.end() :]) is None:
        return True
    return _FACT_AFTER.match(clause[amounts[0].end :]) is not None


def read_wanted(text: str, current: Decimal, *, in_thousands: bool = False) -> Wanted:
    """O novo limite: "12 mil", "mais 2 mil" e "20%" partem todos do limite de hoje.

    `in_thousands`: a conversa já é em milhares, e "não, 12" depois de "10 mil" são 12 mil.
    """
    said = extract_amount(text)
    if said is None:
        return _part_of(text, current) or _ask_which(text)
    if said.period is not None:
        return Wanted()
    if said.currency not in (None, get_country().currency):
        return Wanted(ask=t("parser.value_in_reais"))
    amount = _new_limit(said, current)
    if amount <= 0:
        return Wanted(ask=t("parser.limit_not_positive"))
    if amount > MAX_MONEY:
        return Wanted(ask=t("parser.limit_out_of_range"))
    if said.kind == "absolute" and said.currency is None and amount < _LEAST_PLAUSIBLE:
        if in_thousands:
            return Wanted(amount * 1000)
        return Wanted(ask=t("credit.too_small", amount=format_money(amount)))
    return Wanted(amount)


def _part_of(text: str, current: Decimal) -> Wanted | None:
    """ "Pela metade" e "o dobro" são contas sobre o limite de hoje."""
    if scan(text).found:
        return None
    said = clean(text)
    for pattern, factor in ((_HALF, Decimal("0.5")), (_DOUBLE, Decimal(2))):
        if pattern.search(said):
            return Wanted((current * factor).quantize(CENT))
    return None


def _undoes(text: str) -> bool:
    return any(_JUST_UNDO.fullmatch(said) for said in (clean(text), *clauses(text)))


def _asks_what_if(text: str) -> bool:
    said = clean(text)
    return bool(
        is_question(text) and _WHAT_IF.search(said) and scan(text).found and not _SCORE.search(said)
    )


def _is_only_an_amount(text: str) -> bool:
    """ "Quero 5 mil", sem dizer de quê. Pode ser limite, e pode ser um empréstimo."""
    said, found = clean(text), [item.amount for item in scan(text).found]
    if len(found) != 1 or not asks_for_something(text):
        return False
    amount = found[0]
    return (
        amount.kind == "absolute"
        and amount.period is None
        and amount.currency in (None, get_country().currency)
        and amount.value >= _LEAST_PLAUSIBLE
        and (_ASKS.search(said) is not None or len(said.split()) <= _BARE_AMOUNT_WORDS)
    )


def _new_limit(said: Amount, current: Decimal) -> Decimal:
    if said.kind == "delta":
        amount = current + said.value
    elif said.kind == "percent":
        amount = current * (1 + said.value / 100)
    else:
        amount = said.value
    return amount.quantize(CENT)


def _ask_which(text: str) -> Wanted:
    """Dois valores não se resolvem por palpite: o cliente escolhe."""
    found = scan(text)
    amounts = [item.amount for item in found.found]
    if len(amounts) == 2 and all(item.kind == "absolute" for item in amounts):
        first, second = (format_money(item.value) for item in amounts)
        return Wanted(ask=t("credit.which_amount", first=first, second=second))
    if amounts or found.unclear:
        return Wanted(ask=t("parser.value_single"))
    return Wanted()


class CreditFlow(Flow):
    name = "increase"
    agent = AgentType.CREDIT
    # `amount_only` é o valor dito sem assunto, que ainda precisa de um "é do limite?".
    intents = frozenset({"credit_limit", "request_increase", "decrease_limit", "amount_only"})
    # Os dois só perguntam o valor: o primeiro para reduzir, o segundo para aumentar.
    states = frozenset({State.CREDIT_FLOW, State.CREDIT_INCREASE_FLOW})
    action_types = frozenset({"limit_increase", "limit_decrease"})

    def __init__(self, decisions: DecisionService, actions: ActionDesk) -> None:
        self._decisions = decisions
        self._actions = actions

    async def start(self, turn: Turn) -> Reply:
        standing = await self._decisions.standing(turn.session.customer)
        if turn.intent == "credit_limit":
            card = self._actions.open_action(turn.session)
            return self._show(standing, card if card and card.type in self.action_types else None)
        if is_for_someone_else(turn.text):
            return Reply.done(t("credit.only_yours"))
        if turn.intent == "amount_only" or _asks_what_if(turn.text):
            return await self._foresee(turn, standing)
        lowering = turn.intent == "decrease_limit"
        change = self._lower if lowering else self._raise

        # O valor oferecido só vale para o que foi oferecido: "quero reduzir", com um aumento em
        # aberto, não reduz para o valor do aumento.
        same = turn.offer is not None and turn.offer.intent == turn.intent
        offered = turn.offer.params.get("amount") if turn.offer and same else None
        if (
            offered is not None
            and turn.rules.intent in (None, "confirm")
            and not scan(turn.text).found
        ):
            return await change(turn, offered, standing)

        wanted = Wanted()
        if asks_for_something(turn.text):
            in_thousands = self._card_in_thousands(turn.session)
            current = standing.client.limite_atual
            wanted = read_wanted(turn.text, current, in_thousands=in_thousands)
        if wanted.amount is not None:
            return await change(turn, wanted.amount, standing)
        if wanted.ask is None and lowering and (_UNDO.search(clean(turn.text)) or _undoes(turn.text)):
            return await self._undo(turn, standing)
        if wanted.ask is None and not lowering and self._wants_the_most(turn):
            return await self._raise_to_the_most(turn, standing)
        self._drop_old_proposal(turn.session)
        if wanted.ask:
            return self._ask(wanted.ask, lowering=lowering)
        return self._open_question(turn, standing, lowering=lowering)

    async def glance(self, turn: Turn) -> str | None:
        if turn.intent != "credit_limit":
            return None
        return self._figures(await self._decisions.standing(turn.session.customer))

    async def handle(self, turn: Turn) -> Reply:
        session = turn.session
        lowering = session.state is State.CREDIT_FLOW
        intent = "decrease_limit" if lowering else "request_increase"
        help_text = t("credit.ask_lower_value") if lowering else t("parser.limit_missing")
        suggested = _SUGGESTED in session.flow_data(self.name)
        if turn.control == "yes" and suggested and not lowering:
            # "Para quanto você quer aumentar?" e a pessoa diz "pode ser": é o maior valor que sai na
            # hora. O cartão ainda pergunta antes de gravar.
            standing = await self._decisions.standing(session.customer)
            return await self._raise_to_the_most(turn, standing)
        # "10 mil dólares" cita uma moeda e ainda responde à pergunta. "Qual meu limite?" não.
        if turn.rules.intent not in (None, intent, "reject", "exchange_rate"):
            return Reply.unclear(help_text)
        standing = await self._decisions.standing(session.customer)
        # "O máximo que você puder", depois de ouvir até quanto dá, escolhe. Repetir o teto e a
        # pergunta prendia a pessoa ali.
        chooses_the_most = suggested and self._wants_the_most(turn)
        if not lowering and self._asks_how_much(turn) and not chooses_the_most:
            return self._open_question(turn, standing, lowering=False)
        if _asks_what_if(turn.text):
            return await self._foresee(turn, standing)
        if not asks_for_something(turn.text):
            return Reply.unclear(help_text)

        wanted = read_wanted(turn.text, standing.client.limite_atual)
        if wanted.amount is not None:
            change = self._lower if lowering else self._raise
            return await change(turn, wanted.amount, standing)
        if wanted.ask:
            session.flow_data(self.name).pop(_SUGGESTED, None)
            return self._ask(wanted.ask, lowering=lowering)
        if not lowering and self._wants_the_most(turn):
            return await self._raise_to_the_most(turn, standing)
        return Reply.unclear(help_text)

    def prompt(self, session: Session) -> Reply:
        lowering = session.state is State.CREDIT_FLOW
        return Reply(t("credit.ask_lower_value" if lowering else "credit.ask_value"))

    def cancel(self, session: Session) -> Reply:
        if session.state is not State.CREDIT_FLOW:
            return super().cancel(session)
        return Reply.done(t("menu.cancelled", flow=t("flow_label.decrease")))

    def accepts(self, turn: Turn) -> bool:
        if not asks_for_something(turn.text) or _answers_what_was_paused(turn):
            return False
        said = [item.amount for item in scan(turn.text).found]
        offer = turn.session.offer
        # "Uns 12", com um aumento oferecido, são quase sempre 12 mil. O fluxo confere antes.
        offered = offer is not None and offer.intent in _LIMIT_CHANGES
        least = 1 if offered or self._card_in_thousands(turn.session) else _LEAST_PLAUSIBLE
        return self._wants_the_most(turn) or any(
            item.period is None and (item.kind != "absolute" or item.value >= least)
            for item in said
        )

    def _card_in_thousands(self, session: Session) -> bool:
        """A última pergunta foi "confirma R$ 10.000,00?"."""
        card = self._actions.open_action(session) if session.action_in_focus else None
        if card is None or card.type not in self.action_types or card.proposed is None:
            return False
        return card.proposed >= 1000

    def reads(self, turn: Turn) -> str | None:
        """ "E 1000?" depois de uma recusa, qualquer que seja a oferta em aberto, é outro pedido."""
        session, said = turn.session, clean(turn.text)
        if _STOP_OFFERING.search(said):
            return "reject"
        if turn.rules.intent not in (None, "reject") or asks_if_the_score_moves(turn.text):
            return None
        if is_for_someone_else(turn.text) and _A_LIMIT.search(said):
            # As regras se calam sobre a conta dos outros. O fluxo sabe dizer por que não dá.
            return "request_increase"
        if session.intent in _LIMIT_CHANGES and _undoes(turn.text):
            return "decrease_limit"
        if session.intent not in _HAS_ITS_OWN_UNDO and _ONLY_SAYS_UNDO.fullmatch(said):
            return "decrease_limit"
        asks_to_raise = self._asks_how_much(turn) or _JUST_INCREASE.fullmatch(said)
        if asks_to_raise or _asks_what_if(turn.text):
            return "request_increase"
        about_credit = session.intent in _WHEN_WE_TALKED_CREDIT or (
            session.offer is not None and session.offer.intent in self.intents
        )
        if not about_credit:
            free = session.offer is None or session.offer.intent in _OFFERS_WITHOUT_AN_AMOUNT
            alone = turn.rules.intent is None and free
            return "amount_only" if alone and _is_only_an_amount(turn.text) else None
        if _WHAT_IS_IT_NOW.fullmatch(said):
            return "credit_limit"
        if _JUST_LOWER.fullmatch(said):
            return "decrease_limit"
        if not self.accepts(turn):
            return "request_increase" if _A_BIT_MORE.fullmatch(said) else None
        lowering = session.offer is not None and session.offer.intent == "decrease_limit"
        return "decrease_limit" if lowering else "request_increase"

    async def settled(self, turn: Turn, result: Settled) -> Reply:
        # O assunto é a mudança que acabou de valer, mesmo que o cliente tenha perguntado do pedido
        # antes de confirmar. É ele que dá sentido ao "undo that" seguinte.
        raised = result.action.type == "limit_increase"
        turn.session.intent = "request_increase" if raised else "decrease_limit"
        if raised and isinstance(result.result, DecisionResult):
            return await self._tell(turn, result.result)
        decision = result.decision
        text = describe_decision(decision)
        if decision.outcome == "approved":
            text = t(
                "credit.lowered",
                before=format_money(decision.limit_before),
                after=format_money(decision.limit_after),
            )
        return Reply.done(text, decision=decision, amount=decision.limit_after)

    # ---------------------------------------------------------------- consultar

    def _show(self, standing: CreditStanding, waiting: ProposedAction | None) -> Reply:
        hint, offer = self._next_step(standing)
        text, limit = self._figures(standing), standing.client.limite_atual
        if waiting is not None:
            # O cartão está na tela. Oferecer outro aumento por cima faria o "sim" abrir um segundo.
            confirm = t("action.confirm", summary=describe_action(waiting))
            return Reply.done(confirm, action=waiting, amount=limit).saying(text)
        shown = "\n\n".join(part for part in (text, hint) if part)
        return Reply.done(shown, offer=offer, amount=limit)

    @staticmethod
    def _figures(standing: CreditStanding) -> str:
        # Rótulos curtos no catálogo de propósito: o front monta a tabela de "Rótulo: valor" só
        # até três palavras, para não transformar frases inteiras em linha de tabela.
        return t(
            "credit.limit",
            limit=format_money(standing.client.limite_atual),
            score=standing.client.score,
            ceiling=format_money(standing.ceiling),
        )

    @staticmethod
    def _next_step(standing: CreditStanding) -> tuple[str, Offer | None]:
        """O que dizer depois do limite e o que um "sim" abre, decididos juntos.

        Os dois saíam de lugares diferentes: a frase oferecia a entrevista e o "sim" abria o pedido
        de aumento. E só se oferece o que pode ajudar: quem já está no topo da tabela só tem a
        perder com uma entrevista.
        """
        if (waiting := standing.open_review) is not None:
            requested = format_money(requested_amount(waiting))
            return t("credit.hint_review", requested=requested, protocol=waiting.protocol), None
        if standing.standing == "below_ceiling" and is_stretched(standing.latest_profile):
            # Tem espaço e está apertado: mostra os números e não convida a pedir mais.
            return t("menu.anything_else"), None
        if standing.best_offer is not None:
            hint = t("credit.hint_room", offer=format_money(standing.best_offer))
            return hint, Offer("request_increase", question=t("credit.offer_increase"))
        if standing.standing == "below_ceiling":
            return "", Offer("request_increase", question=t("credit.offer_increase"))
        above = standing.standing == "above_ceiling"
        if standing.interview_can_help:
            key = "hint_above_interview" if above else "hint_interview"
            return t(f"credit.{key}"), Offer("interview", question=t("credit.offer_update"))
        return t("credit.hint_above" if above else "credit.hint_top"), None

    async def _foresee(self, turn: Turn, standing: CreditStanding) -> Reply:
        """O que aconteceria com este valor. Uma pergunta não abre um pedido: oferece um."""
        client = standing.client
        wanted = read_wanted(turn.text, client.limite_atual)
        if wanted.amount is None:
            text = wanted.ask or self._opening(standing, lowering=False)
            return self._ask(text, lowering=False)
        amount, requested = wanted.amount, format_money(wanted.amount)
        self._drop_old_proposal(turn.session)
        # Quem só disse o valor ouve de quê ele é, porque podia ser um empréstimo.
        lead = [t("credit.meant_limit")] if turn.intent == "amount_only" else []
        if amount <= client.limite_atual:
            covered = t("credit.already_covered", requested=requested, limit=format_money(client.limite_atual))
            # "Pra 2 mil", com um limite de 8 mil, pode ser um pedido para reduzir.
            return Reply.done(" ".join([*lead, covered, t("credit.covered_next")]))
        evaluation = (await self._decisions.preview_increase(client.cpf, amount)).evaluation
        if evaluation.outcome == "pending_review" and standing.open_review is not None:
            return self._done(describe_waiting(standing.open_review, client.limite_atual))
        # Sem obstáculo e sem mais nada a dizer, a pergunta do fim conta que passa na hora.
        only_asks = bool(lead) and evaluation.outcome == "approved"
        question = t(f"credit.offer_{'amount' if only_asks else 'this_amount'}", amount=requested)
        offer: Offer | None = Offer("request_increase", question, {"amount": amount})
        if evaluation.outcome == "denied":
            offer = counter_offer(standing) or interview_offer(standing)
        ceiling = format_money(evaluation.ceiling)
        answer = t(f"credit.what_if.{evaluation.outcome}", requested=requested, ceiling=ceiling)
        if only_asks:
            return Reply.done(lead[0], offer=offer)
        text = " ".join([*lead, answer])
        return self._with_offer(text, offer)

    # ----------------------------------------------------------------- perguntar

    def _open_question(self, turn: Turn, standing: CreditStanding, *, lowering: bool) -> Reply:
        if not lowering and standing.best_offer is not None:
            # Sem valor, para não contar como resposta do cliente. Marca só que há um para um "pode ser".
            turn.session.flow_data(self.name)[_SUGGESTED] = None
        if turn.rules.intent == "request_increase" and not self._asks_how_much(turn):
            # Quem já pediu o aumento só precisa dizer o valor. O teto é para quem pergunta quanto dá.
            return self._ask(t("credit.ask_value_intro"), lowering=False)
        return self._ask(self._opening(standing, lowering=lowering), lowering=lowering)

    @staticmethod
    def _ask(text: str, *, lowering: bool) -> Reply:
        return Reply.ask(text, State.CREDIT_FLOW if lowering else State.CREDIT_INCREASE_FLOW)

    @staticmethod
    def _opening(standing: CreditStanding, *, lowering: bool) -> str:
        if lowering:
            return t("credit.ask_lower", limit=format_money(standing.client.limite_atual))
        if standing.best_offer is None:
            return t("credit.ask_value_intro")
        return t("credit.ask_value_up_to", offer=format_money(standing.best_offer))

    @staticmethod
    def _asks_how_much(turn: Turn) -> bool:
        """ "Ganho 11 mil, quanto você libera?" tem resposta, e ela não é um pedido."""
        if _HOW_MUCH.search(clean(turn.text)):
            return True
        about_credit = turn.session.intent in _WHEN_WE_TALKED_CREDIT
        return about_credit and any(_HOW_MUCH_THEN.fullmatch(part) for part in clauses(turn.text))

    # ------------------------------------------------------------------ aumentar

    @staticmethod
    def _wants_the_most(turn: Turn) -> bool:
        return not is_question(turn.text) and _MAXIMUM.search(clean(turn.text)) is not None

    async def _raise_to_the_most(self, turn: Turn, standing: CreditStanding) -> Reply:
        if standing.best_offer is not None:
            return await self._raise(turn, standing.best_offer, standing)
        text = t("credit.no_room", limit=format_money(standing.client.limite_atual))
        return self._with_offer(text, interview_offer(standing))

    async def _raise(self, turn: Turn, amount: Decimal, standing: CreditStanding) -> Reply:
        session = turn.session
        if _asks_less(turn.text, amount, standing.client.limite_atual):
            # O assunto aberto era um aumento, e a frase pede o contrário. Sem isto, "reduz para 3
            # mil" ficava registrado como mais um pedido de aumento.
            session.intent = "decrease_limit"
            return await self._lower(turn, amount, standing)
        self._drop_old_proposal(session)
        preview = await self._decisions.preview_increase(session.customer, amount)
        evaluation = preview.evaluation
        if evaluation.outcome == "pending_review" and standing.open_review is not None:
            return self._done(
                describe_increase(DecisionResult(standing.open_review, "already_open"))
            )
        if evaluation.outcome in ("approved", "pending_review"):
            outcome = t(f"trace.outcome.{evaluation.outcome}")
            add_step("policy", t("trace.policy_preview"), f"{evaluation.rule_id}: {outcome}")
            action = self._actions.propose(
                session,
                "limit_increase",
                current=preview.limit_before,
                proposed=preview.requested,
                expected_outcome=evaluation.outcome,
            )
            return self._propose(action, what_happens(evaluation))
        # Nada muda no limite, então não há o que confirmar: registra e explica agora.
        result = await self._decisions.apply_increase(
            session.customer, amount, expected_limit=preview.limit_before, confirmed=False
        )
        return await self._tell(turn, result)

    async def note_on(self, action: ProposedAction, session: Session) -> str:
        if action.type != "limit_increase" or action.proposed is None:
            return t("credit.lower_note")
        preview = await self._decisions.preview_increase(session.customer, action.proposed)
        # Se a resposta mudou desde a proposta, quem diz é a confirmação, que refaz a conta.
        if preview.evaluation.outcome != action.expected_outcome:
            return ""
        return what_happens(preview.evaluation)

    async def _tell(self, turn: Turn, result: DecisionResult) -> Reply:
        """O resultado de um pedido de aumento e, se foi recusado, o melhor caminho a partir dele."""
        decision, text = result.decision, describe_increase(result)
        if result.status == "already_open":
            # A decisão é a do pedido antigo. Mostrá-la como nova diria que este foi aceito.
            return self._done(text)
        if decision.outcome == "already_covered":
            return Reply.done(f"{text}\n\n{t('credit.covered_next')}", decision=decision)
        if decision.outcome != "denied":
            now = decision.limit_after if decision.outcome == "approved" else None
            return self._done(text, decision=decision, amount=now)

        text = describe_denial_with_card(decision)
        standing = await self._decisions.standing(turn.session.customer)
        offer = (
            counter_offer(standing) or interview_offer(standing) or review_offer(decision, standing)
        )
        return self._with_offer(text, offer, decision=decision)

    # ------------------------------------------------------------------- reduzir

    async def _lower(self, turn: Turn, amount: Decimal, standing: CreditStanding) -> Reply:
        self._drop_old_proposal(turn.session)
        current = standing.client.limite_atual
        if amount >= current:
            text = t(
                "credit.nothing_to_lower", requested=format_money(amount), limit=format_money(current)
            )
            return self._ask(text, lowering=True)
        action = self._actions.propose(
            turn.session,
            "limit_decrease",
            current=current,
            proposed=amount,
            expected_outcome="approved",
        )
        notes = [t("credit.lower_note")]
        if (waiting := standing.open_review) is not None:
            requested = format_money(requested_amount(waiting))
            notes.append(t("credit.lower_closes_review", requested=requested))
        return self._propose(action, " ".join(notes))

    async def _undo(self, turn: Turn, standing: CreditStanding) -> Reply:
        """ "Cancela esse aumento": o que está na tela, o que está na fila ou o que já foi feito."""
        session = turn.session
        proposal = self._actions.open_action(session)
        decisions = await self._decisions.list_decisions(session.customer)
        last = next((item for item in decisions if item.limit_after != item.limit_before), None)
        if proposal and proposal.type == "limit_increase":
            puts_back = _PUT_BACK.search(clean(turn.text)) is not None
            if puts_back and last is not None and proposal.proposed == last.limit_before:
                # O cartão aberto já devolve o limite antigo: recusá-lo faria o contrário do pedido.
                return await self._raise(turn, last.limit_before, standing)
            self._actions.reject(session, proposal.id)
            return Reply.done(t("action.rejected"))

        waiting = standing.open_review
        if waiting and (last is None or waiting.created_at > last.created_at):
            text = describe_waiting(waiting, standing.client.limite_atual)
            return Reply.done(text, offer=withdraw_offer(waiting))
        if last is None or last.limit_before <= 0:
            limit = format_money(standing.client.limite_atual)
            return self._ask(t("credit.nothing_to_undo", limit=limit), lowering=True)
        # Voltar ao limite antigo pode ser subir: depois de uma redução, passa pela análise.
        change = self._lower if last.limit_before < last.limit_after else self._raise
        return await change(turn, last.limit_before, standing)

    # -------------------------------------------------------------------- comuns

    def _drop_old_proposal(self, session: Session) -> None:
        """Quem pede outro valor desistiu do anterior, mesmo que o novo não vire proposta.

        Sem isto, o cartão antigo continuava confirmável embaixo da recusa do pedido novo.
        """
        proposal = self._actions.open_action(session)
        if proposal and proposal.type in self.action_types:
            self._actions.reject(session, proposal.id)

    @staticmethod
    def _propose(action: ProposedAction, note: str) -> Reply:
        summary = f"{describe_action(action)}\n{note}"
        return Reply.done(
            t("action.confirm", summary=summary), action=action, amount=action.proposed
        )

    @staticmethod
    def _done(text: str, *, decision: Decision | None = None, **signals: object) -> Reply:
        # O cartão da decisão encerra a resposta. Sem ele, ela termina devolvendo a palavra.
        if decision is None:
            text = f"{text}\n\n{t('menu.anything_else')}"
        return Reply.done(text, decision=decision, **signals)

    def _with_offer(
        self,
        text: str,
        offer: Offer | None,
        *,
        decision: Decision | None = None,
        **signals: object,
    ) -> Reply:
        if offer is None:
            return self._done(text, decision=decision, **signals)
        return Reply.done(text, offer=offer, decision=decision, **signals)
