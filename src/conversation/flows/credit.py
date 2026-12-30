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

from src.agents.credito import describe_increase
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
from src.conversation.session import AgentType, Offer, Session, State
from src.i18n import t
from src.models.money import CENT, MAX_MONEY
from src.nlu import lexicon
from src.nlu.amounts import Amount, extract_amount, scan
from src.nlu.rules import is_for_someone_else, is_negated, is_question
from src.nlu.text import clauses, clean
from src.observability.trace import add_step
from src.policy.credit_policy import RULE_DECLARED_DATA, Evaluation
from src.services.decision_service import (
    CreditStanding,
    DecisionResult,
    DecisionService,
    find_protocol,
)
from src.utils.formatting import format_brl

# "Quero 5" costuma ser "5 mil". Abaixo disto, sem dizer "reais", perguntamos em vez de supor.
_LEAST_PLAUSIBLE = Decimal("100")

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
    r"|you people|(?:do|does) (?:people|customers|clients|most)|keeps? (?:trying|offering|asking)"
    r"|voces (?:vivem|ficam|so sabem)|nao aguento|(?:tired|sick) of|cansad[oa] de"
    r"|vizinh[oa]|colegas?|neighbou?r|coworker|colleague"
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
# Sozinho, "quero desfazer" só tem assunto logo depois de uma mudança de limite.
_JUST_UNDO = re.compile(
    r"(?:(?:quero|queria|posso|pode|da pra|i want to|i d like to|can i|can you|please|por favor) )*"
    r"(?:desfazer|desfaz|desfaca|reverter|reverte|undo|reverse|revert)"
    r"(?: (?:isso|esse|essa|este|esta|o|a|it|this|that|the))?"
    r"(?: (?:aumento|reducao|mudanca|alteracao|increase|decrease|reduction|change))?"
    r"(?: (?:por favor|please))?"
)
# "Quanto você libera?": a política sabe responder, e as regras gerais não leem como pedido.
_HOW_MUCH = re.compile(
    r"(?<!\w)(?:quanto (?:(?:que )?(?:voce|voces|o banco|eu|da pra) )?"
    r"(?:libera\w*|aprova\w*|posso pedir|consigo pedir|pedir)"
    r"|how much (?:can|could|would|will|do) (?:i|you) (?:ask|request|approve|give|offer|lend)"
    r"|(?:maximo|maior limite) (?:que )?(?:voce|voces|eu|posso|consigo|da pra)"
    r"|(?:most|maximum|highest limit) (?:that )?(?:you|i) (?:can|could))(?!\w)"
)
_LIMIT_CHANGES = frozenset({"request_increase", "decrease_limit"})
_WHEN_WE_TALKED_CREDIT = frozenset(
    {"credit_limit", "request_increase", "decrease_limit", "explain_decision", "request_status",
     "score_info", "interview"}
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


def read_wanted(text: str, current: Decimal) -> Wanted:
    """O novo limite: "12 mil", "mais 2 mil" e "20%" partem todos do limite de hoje."""
    said = extract_amount(text)
    if said is None:
        return _ask_which(text)
    if said.period is not None:
        return Wanted()
    if said.currency not in (None, "BRL"):
        return Wanted(ask=t("parser.value_in_reais"))
    amount = _new_limit(said, current)
    if amount <= 0:
        return Wanted(ask=t("parser.limit_not_positive"))
    if amount > MAX_MONEY:
        return Wanted(ask=t("parser.limit_out_of_range"))
    if said.kind == "absolute" and said.currency is None and amount < _LEAST_PLAUSIBLE:
        return Wanted(ask=t("credit.too_small", amount=format_brl(amount)))
    return Wanted(amount)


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
        first, second = (format_brl(item.value) for item in amounts)
        return Wanted(ask=t("credit.which_amount", first=first, second=second))
    if amounts or found.unclear:
        return Wanted(ask=t("parser.value_single"))
    return Wanted()


class CreditFlow(Flow):
    name = "increase"
    agent = AgentType.CREDIT
    intents = frozenset({"credit_limit", "request_increase", "decrease_limit"})
    # Os dois só perguntam o valor: o primeiro para reduzir, o segundo para aumentar.
    states = frozenset({State.CREDIT_FLOW, State.CREDIT_INCREASE_FLOW})
    action_types = frozenset({"limit_increase", "limit_decrease"})

    def __init__(self, decisions: DecisionService, actions: ActionDesk) -> None:
        self._decisions = decisions
        self._actions = actions

    async def start(self, turn: Turn) -> Reply:
        standing = await self._decisions.standing(turn.session.cpf)
        if turn.intent == "credit_limit":
            return self._show(standing)
        if is_for_someone_else(turn.text):
            return Reply.done(t("credit.only_yours"))
        lowering = turn.intent == "decrease_limit"
        change = self._lower if lowering else self._raise

        offered = turn.offer.params.get("amount") if turn.offer else None
        if (
            offered is not None
            and turn.rules.intent in (None, "confirm")
            and not scan(turn.text).found
        ):
            return await change(turn, offered, standing)

        wanted = Wanted()
        if asks_for_something(turn.text):
            wanted = read_wanted(turn.text, standing.client.limite_atual)
        if wanted.amount is not None:
            return await change(turn, wanted.amount, standing)
        if wanted.ask is None and lowering and _UNDO.search(clean(turn.text)):
            return await self._undo(turn, standing)
        if wanted.ask is None and not lowering and self._wants_the_most(turn):
            return await self._raise_to_the_most(turn, standing)
        self._drop_old_proposal(turn.session)
        return self._ask(
            wanted.ask or self._opening(standing, lowering=lowering), lowering=lowering
        )

    async def handle(self, turn: Turn) -> Reply:
        session = turn.session
        lowering = session.state is State.CREDIT_FLOW
        intent = "decrease_limit" if lowering else "request_increase"
        help_text = t("credit.ask_lower_value") if lowering else t("parser.limit_missing")
        # "10 mil dólares" cita uma moeda e ainda responde à pergunta. "Qual meu limite?" não.
        if turn.rules.intent not in (None, intent, "reject", "exchange_rate"):
            return Reply.unclear(help_text)
        standing = await self._decisions.standing(session.cpf)
        if not lowering and self._asks_how_much(turn):
            return self._ask(self._opening(standing, lowering=False), lowering=False)
        if not asks_for_something(turn.text):
            return Reply.unclear(help_text)

        wanted = read_wanted(turn.text, standing.client.limite_atual)
        if wanted.amount is not None:
            change = self._lower if lowering else self._raise
            return await change(turn, wanted.amount, standing)
        if wanted.ask:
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
        label = t("flow_label.decrease")
        return Reply.done(t("menu.cancelled", flow=label, menu=t("menu.list")))

    def accepts(self, turn: Turn) -> bool:
        if not asks_for_something(turn.text) or _answers_what_was_paused(turn):
            return False
        said = [item.amount for item in scan(turn.text).found]
        return self._wants_the_most(turn) or any(
            item.period is None and (item.kind != "absolute" or item.value >= _LEAST_PLAUSIBLE)
            for item in said
        )

    def reads(self, turn: Turn) -> str | None:
        """ "E 1000?" depois de uma recusa, qualquer que seja a oferta em aberto, é outro pedido."""
        session = turn.session
        if turn.rules.intent not in (None, "reject"):
            return None
        if session.intent in _LIMIT_CHANGES and _JUST_UNDO.fullmatch(clean(turn.text)):
            return "decrease_limit"
        if self._asks_how_much(turn):
            return "request_increase"
        about_credit = session.intent in _WHEN_WE_TALKED_CREDIT or (
            session.offer is not None and session.offer.intent in self.intents
        )
        if not about_credit or not self.accepts(turn):
            return None
        lowering = session.offer is not None and session.offer.intent == "decrease_limit"
        return "decrease_limit" if lowering else "request_increase"

    async def settled(self, turn: Turn, result: Settled) -> Reply:
        if result.action.type == "limit_increase":
            return await self._tell(turn, result.result)
        decision = result.decision
        text = describe_decision(decision)
        if decision.outcome == "approved":
            text = t(
                "credit.lowered",
                before=format_brl(decision.limit_before),
                after=format_brl(decision.limit_after),
            )
        return Reply.done(f"{text}\n\n{t('menu.anything_else')}", decision=decision)

    # ---------------------------------------------------------------- consultar

    def _show(self, standing: CreditStanding) -> Reply:
        hint, offer = self._next_step(standing)
        # Rótulos curtos no catálogo de propósito: o front monta a tabela de "Rótulo: valor" só
        # até três palavras, para não transformar frases inteiras em linha de tabela.
        text = t(
            "credit.limit",
            limit=format_brl(standing.client.limite_atual),
            score=standing.client.score,
            ceiling=format_brl(standing.ceiling),
        )
        return Reply.done("\n\n".join(part for part in (text, hint) if part), offer=offer)

    @staticmethod
    def _next_step(standing: CreditStanding) -> tuple[str, Offer | None]:
        """O que dizer depois do limite e o que um "sim" abre, decididos juntos.

        Os dois saíam de lugares diferentes: a frase oferecia a entrevista e o "sim" abria o pedido
        de aumento. E só se oferece o que pode ajudar: quem já está no topo da tabela só tem a
        perder com uma entrevista.
        """
        if (waiting := standing.open_review) is not None:
            requested = format_brl(waiting.requested)
            return t("credit.hint_review", requested=requested, protocol=waiting.protocol), None
        if standing.best_offer is not None:
            hint = t("credit.hint_room", offer=format_brl(standing.best_offer))
            return hint, Offer("request_increase", question=t("credit.offer_increase"))
        if standing.standing == "below_ceiling":
            return "", Offer("request_increase", question=t("credit.offer_increase"))
        above = standing.standing == "above_ceiling"
        if standing.interview_can_help:
            key = "hint_above_interview" if above else "hint_interview"
            return t(f"credit.{key}"), Offer("interview", question=t("credit.offer_update"))
        return t("credit.hint_above" if above else "credit.hint_top"), None

    # ----------------------------------------------------------------- perguntar

    @staticmethod
    def _ask(text: str, *, lowering: bool) -> Reply:
        return Reply.ask(text, State.CREDIT_FLOW if lowering else State.CREDIT_INCREASE_FLOW)

    @staticmethod
    def _opening(standing: CreditStanding, *, lowering: bool) -> str:
        limit = format_brl(standing.client.limite_atual)
        if lowering:
            return t("credit.ask_lower", limit=limit)
        if standing.best_offer is None:
            return t("credit.ask_value_intro")
        return t("credit.ask_value_up_to", limit=limit, offer=format_brl(standing.best_offer))

    @staticmethod
    def _asks_how_much(turn: Turn) -> bool:
        """ "Ganho 11 mil, quanto você libera?" tem resposta, e ela não é um pedido."""
        return _HOW_MUCH.search(clean(turn.text)) is not None

    # ------------------------------------------------------------------ aumentar

    @staticmethod
    def _wants_the_most(turn: Turn) -> bool:
        return not is_question(turn.text) and _MAXIMUM.search(clean(turn.text)) is not None

    async def _raise_to_the_most(self, turn: Turn, standing: CreditStanding) -> Reply:
        if standing.best_offer is not None:
            return await self._raise(turn, standing.best_offer, standing)
        text = t("credit.no_room", limit=format_brl(standing.client.limite_atual))
        return self._with_offer(text, interview_offer(standing))

    async def _raise(self, turn: Turn, amount: Decimal, standing: CreditStanding) -> Reply:
        session = turn.session
        if _asks_less(turn.text, amount, standing.client.limite_atual):
            # O assunto aberto era um aumento, e a frase pede o contrário. Sem isto, "reduz para 3
            # mil" ficava registrado como mais um pedido de aumento.
            session.intent = "decrease_limit"
            return await self._lower(turn, amount, standing)
        self._drop_old_proposal(session)
        preview = await self._decisions.preview_increase(session.cpf, amount)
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
            return self._propose(action, self._what_happens(evaluation))
        # Nada muda no limite, então não há o que confirmar: registra e explica agora.
        result = await self._decisions.apply_increase(
            session.cpf, amount, expected_limit=preview.limit_before, confirmed=False
        )
        return await self._tell(turn, result)

    @staticmethod
    def _what_happens(evaluation: Evaluation) -> str:
        """O que a confirmação faz, dito antes de ela acontecer."""
        if evaluation.outcome == "approved":
            return t("credit.will_approve")
        declared = evaluation.rule_id == RULE_DECLARED_DATA
        key = "credit.will_review_declared" if declared else "credit.will_review"
        return t(key, ceiling=format_brl(evaluation.ceiling))

    async def _tell(self, turn: Turn, result: DecisionResult) -> Reply:
        """O resultado de um pedido de aumento e, se foi recusado, o melhor caminho a partir dele."""
        decision, text = result.decision, describe_increase(result)
        if result.status == "already_open":
            # A decisão é a do pedido antigo. Mostrá-la como nova diria que este foi aceito.
            return self._done(text)
        if decision.outcome == "already_covered":
            return Reply.done(f"{text} {t('credit.covered_next')}", decision=decision)
        if decision.outcome != "denied":
            return self._done(text, decision=decision)

        standing = await self._decisions.standing(turn.session.cpf)
        counter, interview = counter_offer(standing), interview_offer(standing)
        review = review_offer(decision, standing)
        offer = counter or interview or review
        others = [
            t(key)
            for other, key in (
                (interview, "credit.also_interview"),
                (review, "credit.also_review"),
            )
            if other is not None and other is not offer
        ]
        if others:
            text = f"{text}\n\n{' '.join(others)}"
        return self._with_offer(text, offer, decision=decision)

    # ------------------------------------------------------------------- reduzir

    async def _lower(self, turn: Turn, amount: Decimal, standing: CreditStanding) -> Reply:
        self._drop_old_proposal(turn.session)
        current = standing.client.limite_atual
        if amount >= current:
            text = t(
                "credit.nothing_to_lower", requested=format_brl(amount), limit=format_brl(current)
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
            requested = format_brl(waiting.requested)
            notes.append(t("credit.lower_closes_review", requested=requested))
        return self._propose(action, " ".join(notes))

    async def _undo(self, turn: Turn, standing: CreditStanding) -> Reply:
        """ "Cancela esse aumento": o que está na tela, o que está na fila ou o que já foi feito."""
        session = turn.session
        proposal = self._actions.open_action(session)
        if proposal and proposal.type == "limit_increase":
            self._actions.reject(session, proposal.id)
            return Reply.done(t("action.rejected"))

        decisions = await self._decisions.list_decisions(session.cpf)
        last = next((item for item in decisions if item.limit_after != item.limit_before), None)
        waiting = standing.open_review
        if waiting and (last is None or waiting.created_at > last.created_at):
            return Reply.done(describe_waiting(waiting), offer=withdraw_offer(waiting))
        if last is None or last.limit_before <= 0:
            limit = format_brl(standing.client.limite_atual)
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
        return Reply.done(t("action.confirm", summary=summary), action=action)

    @staticmethod
    def _done(text: str, **signals: object) -> Reply:
        return Reply.done(f"{text}\n\n{t('menu.anything_else')}", **signals)

    def _with_offer(self, text: str, offer: Offer | None, **signals: object) -> Reply:
        if offer is None:
            return self._done(text, **signals)
        return Reply.done(text, offer=offer, **signals)
