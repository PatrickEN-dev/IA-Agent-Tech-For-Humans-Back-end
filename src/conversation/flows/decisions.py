"""As decisões já tomadas: por que foi assim, o que mudaria, em que pé está e quem pode rever.

Tudo sai do registro gravado, nunca de memória da conversa: a mesma pergunta feita amanhã, em outra
sessão ou no outro idioma, tem a mesma resposta.
"""

import re
from collections.abc import Callable, Sequence
from dataclasses import replace

from src.agents.credito import main_reasons
from src.conversation import about
from src.conversation.actions import ActionDesk, ProposedAction, describe_action
from src.conversation.flow import OneTurnFlow, Reply, Turn
from src.conversation.flows.credit_offers import (
    counter_offer,
    describe_waiting,
    interview_offer,
    review_offer,
    withdraw_offer,
)
from src.conversation.flows.situation import (
    is_a_denial,
    is_it_final,
    next_steps,
    why_not_more,
)
from src.conversation.questions import asks_if_final, asks_what_now, asks_why_not_more
from src.conversation.session import AgentType, Offer, State
from src.country import country_for_version, policy_for_version
from src.i18n import t
from src.models.domain import Decision
from src.nlu.amounts import scan
from src.nlu.rules import is_negated, is_question
from src.nlu.text import clauses, clean
from src.observability.trace import add_step
from src.policy.credit_policy import CLOSED_BY_CUSTOMER
from src.policy.explanation import Reason, describe_score_change, explain
from src.services.decision_service import (
    CreditStanding,
    DecisionService,
    find_protocol,
    requested_amount,
)
from src.services.review_service import MAX_REASON_LENGTH, ReviewService
from src.utils import clock
from src.utils.formatting import format_date, format_money

# Só o "por quê?", sem dizer do quê. O assunto é a última resposta.
_JUST_WHY = re.compile(
    r"(?:(?:e|mas|and|but|ok|ué|ue|entao|so) )*"
    r"(?:(?:pode |voce pode |can you |could you )?(?:me )?(?:dizer|explicar|explica|tell me|explain)(?: me)? ?)?"
    r"(?:(?:o )?por ?que|porque|pq|why|how come|qual (?:foi )?(?:o )?motivo|what is the reason)?"
    r"(?: (?:the hell|the heck|on earth|diabos|raios|cargas d agua))?"
    r"(?: (?:nao|not|isso|that|disso|is that|so))?"
)
_WHAT_CHANGES = re.compile(
    r"(?<!\w)(?:o que|oque|what|how)(?: \w+){0,3} (?:mudaria|mudar|muda|mudasse|falta|faltou|change"
    r"|changes|missing|different)(?!\w)"
    r"|(?<!\w)(?:o que|oque|como) (?:e que )?(?:eu )?(?:faco|posso fazer|devo fazer|tenho que fazer"
    r"|preciso(?: fazer)?)(?!\w)"
    # "What can I do here?" quer saber do assistente, não da recusa.
    r"|(?<!\w)what (?:do i (?:need|have) to|can i|should i) do(?!\w)(?! (?:here|with|on) ?(?!it|that))"
    r"|(?<!\w)how (?:do|can) i get (?:it|that|there)(?!\w)"
    r"|(?<!\w)what (?:would|do|will) i need (?:to (?:get|have|do|reach)|for) (?:it|that|this)(?!\w)"
    r"|(?<!\w)(?:o que|como|what|how)(?: \w+){0,5} (?:aprovad[oa]|aprovar|aprovem|aprovacao|approved"
    r"|approve|approval|get a yes)(?!\w)"
)
_REVIEW = re.compile(
    r"(?<!\w)(?:"
    r"(?:revisao|reanalise|analise) (?:humana|de uma pessoa|por uma pessoa|da decisao)"
    r"|(?:uma pessoa|alguem|um humano|um analista|humano)(?: \w+){0,2} (?:revis\w+|reanalis\w+|analis\w+|olh\w+|reve(?:r|ja)?)"
    r"|(?:revis\w+|reve(?:r|ja)|reanalis\w+|contest\w+|recorrer)(?: \w+){0,3} (?:decisao|recusa|negativa|pedido|resultado)"
    r"|(?:outra pessoa|outro (?:analista|humano))(?: \w+){0,2} (?:ve(?:r|ja)|olh\w+|analis\w+|avali\w+|decid\w+)"
    r"|human (?:review|check)|(?:manual|second) review|second (?:look|opinion)"
    r"|(?:a |an )?(?:person|human|someone|somebody|analyst)(?: \w+){0,2} (?:review|check|look)\w*"
    r"|(?:review|appeal|dispute|contest|reconsider)(?: \w+){0,3} (?:decision|denial|refusal|request)"
    r"|(?:want|like) to (?:appeal|dispute|contest)|(?:how (?:do|can)|can|could|may) i (?:appeal|dispute|contest)"
    r"|(?:como|posso|quero) (?:eu )?(?:faco para |posso )?(?:contesto|recorro|contestar|recorrer)"
    r")(?!\w)"
)
# O texto da recusa diz "se você discorda". Quem responde com essa palavra ainda não pediu a revisão.
_DISAGREES = re.compile(
    r"(?:(?:eu|mas|e|i|but|pois|entao|well|isso|that|it) )*(?:nao concordo|discordo|nao acho justo"
    r"|(?:(?:e|foi|is|was) )?(?:muito |very |so )?(?:injust[oa]|unfair)|(?:is|was) not fair|disagree|do not agree)"
    r"(?: (?:com (?:isso|essa decisao|a decisao|voces?)|nao|with (?:this|that|the decision|you)|at all|de jeito nenhum))*"
)
_WHY = re.compile(r"(?<!\w)(?:por ?que|pq|motivo|why|reason)(?!\w)")
_PROGRESS = re.compile(r"(?<!\w)(?:status|andamento|situacao|resposta|novidade|news|update)(?!\w)")
# "Como está meu pedido?" não traz nenhuma das palavras acima, e "e o meu pedido?" nem verbo tem.
_HOW_IS_IT = re.compile(
    r"(?:^e|(?<!\w)(?:como|onde|a quantas) (?:esta|ta|anda|vai|ficou|andam|estao)(?: indo)?"
    r"|(?<!\w)(?:how|where) (?:is|are)|(?<!\w)(?:how|what) about) "
    r"(?:(?:o|a|os|as) )?(?:meus?|minhas?|my) (?:pedidos?|solicitac(?:ao|oes)|requests?)(?!\w)"
)
# "Show me my past requests": o mais novo com o estado dele é o que há para mostrar.
_MY_PAST_REQUESTS = re.compile(
    r"(?<!\w)(?:(?:show|see|list|view|check|ver|mostr\w+|lista\w*)(?: \w+){0,2} )?(?:my|meus|minhas) "
    r"(?:(?:past|previous|old|last|latest|recent|other|earlier|ultim[oa]s|antig[oa]s) )?"
    r"(?:requests|applications|decisions|pedidos|solicitacoes|decisoes)(?: (?:anteriores|antig[oa]s|passad[oa]s))?"
)
# "Status", "alguma novidade?", "quanto tempo demora?": só têm assunto depois de um pedido.
_ANY_NEWS = re.compile(
    r"(?:(?:e|e ai|and|so|entao|oi|hey|ja|tem|teve|any|some|alguma?|is there|the|o|a) )*"
    r"(?:status|andamento|novidades?|resposta|retorno|news|updates?|progress|answer)"
    r"(?: (?:ai|yet|agora|now|dele|disso|on (?:it|that)|do (?:meu )?pedido))*"
    # "O time de crédito respondeu?"
    r"|(?:(?:e|ja|o|a|did|has|have|the) )*(?:time|equipe|pessoal|analista|alguem|team|analyst|anyone|somebody)"
    r"(?: (?:de|do|da) \w+| credit)?(?: ja)? (?:responde(?:u|ram)|decidi(?:u|ram)|analis(?:ou|aram)"
    r"|answer(?:ed)?|repl(?:y|ied)|respond(?:ed)?|decided?)(?: (?:yet|ja|me|alguma coisa))*"
)
HOW_LONG = re.compile(
    r"(?<!\w)(?:quanto tempo|demora\w*|qual (?:e )?o prazo|quando (?:sai|respondem|vao responder|fica pronto)"
    r"|how (?:much )?long(?:er)?|when will (?:i|you|they|it)|quem (?:vai|e que vai) (?:olhar|ver|analisar)"
    r"|who (?:will|is going to|would) (?:look|review|check|see))(?!\w)"
)
_WITHDRAW = re.compile(r"(?<!\w)(?:cancel\w*|desist\w*|retir\w+|withdraw\w*|drop|take back)(?!\w)")
_CANCEL_THIS = re.compile(r"^(?:cancela|cancele|cancelar|cancel) (?:isso|iss[oa]|tudo|essa? \w+|it|this|that)(?: \w+)?$")
_SCORE = re.compile(r"(?<!\w)(?:scores?|pontuacao|entrevista|interview)(?!\w)")
_DENIAL = re.compile(
    r"(?<!\w)(?:neg(?:ad|ar|ou|at)\w*|recus\w*|reprov\w*|den(?:y|ied|ial)|reject\w*|refus\w*"
    r"|declin\w*|turned down|nao aprov\w*|not approve\w*)(?!\w)"
)
_CHANGE = re.compile(
    r"(?<!\w)(?:a?baix\w+|caiu|diminu\w+|reduz\w*|cort\w+|mud(?:ou|aram)|alter\w+|mexeu|aument(?:ou|aram|ado)"
    r"|subi\w+|era|quem|drop\w*|lower\w*|cut|chang\w+|raised|increased|decreased|was|who|anymore)(?!\w)"
)
_ABOUT_A_REQUEST = frozenset(
    {"request_increase", "explain_decision", "request_status", "request_review", "withdraw_request"}
)
_LIMIT_CARDS = frozenset({"limit_increase", "limit_decrease"})
_AFTER_A_DECISION = frozenset(
    {"request_increase", "decrease_limit", "interview", "explain_decision", "request_status",
     "request_review", "withdraw_request", "amount_only"}
)  # fmt: skip
# Depois destes assuntos, "e agora?" e "é o máximo?" não falam do limite. E listar aumentos a quem
# acabou de contar um roubo ou um aperto seria vender em cima do problema.
_ANOTHER_SUBJECT = frozenset(
    {"exchange_rate", "my_data", "urgent_security", "human_handoff", "support_status",
     "unsupported_service", "hardship"}
)  # fmt: skip
_TALKS_ABOUT_THE_LIMIT = frozenset(
    {State.AUTHENTICATED, State.CREDIT_FLOW, State.CREDIT_INCREASE_FLOW}
)


def _disagrees(text: str) -> bool:
    return any(_DISAGREES.fullmatch(clause) for clause in clauses(text))


def _gives_up(turn: Turn) -> bool:
    """ "Cancela" ou "cancela isso", sem dizer o quê."""
    return turn.control == "cancel" or _CANCEL_THIS.search(clean(turn.text)) is not None


def asks_for_news(text: str) -> bool:
    return any(_ANY_NEWS.fullmatch(said) for said in (clean(text), *clauses(text)))


class DecisionFlow(OneTurnFlow):
    name = "decision"
    agent = AgentType.CREDIT
    intents = frozenset(
        {"explain_decision", "request_status", "request_review", "withdraw_request"}
    )

    def __init__(
        self, decisions: DecisionService, reviews: ReviewService, actions: ActionDesk
    ) -> None:
        self._decisions = decisions
        self._reviews = reviews
        self._actions = actions

    async def start(self, turn: Turn) -> Reply:
        if turn.intent == "request_review":
            return await self._request_review(turn)
        if turn.intent == "withdraw_request":
            return await self._withdraw(turn)
        # "Por que meu pedido foi negado?" cita um pedido e quer o motivo, não o andamento.
        if turn.intent == "request_status" and not _WHY.search(clean(turn.text)):
            return await self._status(turn)
        return await self._explain(turn)

    async def glance(self, turn: Turn) -> str | None:
        if turn.intent != "request_status":
            return None
        standing = await self._decisions.standing(turn.session.customer)
        if standing.open_review is None:
            return await self._last_request(turn)
        return describe_waiting(standing.open_review, standing.client.limite_atual)

    def reads(self, turn: Turn) -> str | None:
        said = clean(turn.text)
        if _REVIEW.search(said) and not is_negated(turn.text):
            return "request_status" if _PROGRESS.search(said) else "request_review"
        session = turn.session
        about_request = session.intent in _ABOUT_A_REQUEST and not session.action_in_focus
        if about_request and (asks_for_news(turn.text) or HOW_LONG.search(said)):
            return "request_status"
        if turn.rules.intent not in (None, "reject"):
            return None
        after_decision = session.intent in _AFTER_A_DECISION and not session.action_in_focus
        if after_decision and _disagrees(turn.text):
            return "request_review"
        if _gives_up(turn) and session.offer is None and session.intent in _ABOUT_A_REQUEST:
            # "Cancela", com um pedido na fila, é sobre ele. Um "tudo bem" deixava a pessoa achar que
            # tinha cancelado.
            return "request_status"
        if _HOW_IS_IT.search(said) or _MY_PAST_REQUESTS.fullmatch(said):
            return "request_status"
        if (find_protocol(turn.text) or "").startswith("BA"):
            return "request_status" if _PROGRESS.search(said) else "explain_decision"
        if session.action_in_focus or session.intent not in _AFTER_A_DECISION:
            return None
        if _WHAT_CHANGES.search(said) or self._just_asks_why(turn.text):
            return "explain_decision"
        return None

    async def aside(self, turn: Turn) -> str | None:
        session = turn.session
        card = self._actions.open_action(session) if session.action_in_focus else None
        if card is None and (
            session.intent in _ANOTHER_SUBJECT or session.state not in _TALKS_ABOUT_THE_LIMIT
        ):
            return None
        waiting = card is not None or session.offer is not None or session.state is not State.AUTHENTICATED
        # "Só isso?" embaixo do resumo da entrevista pergunta se acabou, e não por que o valor é baixo.
        shows_an_amount = waiting and (card is None or card.type != "profile_update")
        # Sem nada em aberto, o que as regras já leem como "por quê?" traz a decisão gravada.
        why = (waiting or turn.rules.intent != "explain_decision") and asks_why_not_more(
            turn.text, shows_an_amount=shows_an_amount
        )
        final = asks_if_final(turn.text)
        # Com um cartão na tela o próximo passo é ele, e repeti-lo já diz o que o "sim" faz.
        now = card is None and session.state is State.AUTHENTICATED and asks_what_now(turn.text)
        if not (why or final or now):
            return None

        standing = await self._decisions.standing(session.customer)
        last = next(iter(await self._decisions.list_decisions(session.customer)), None)
        if last is not None:
            add_step("tool", t("trace.decision_record"), last.protocol)
        if final:
            return is_it_final(standing, last, card)
        if now:
            return next_steps(_describe_last(last) if last else None, standing, last)
        if card is None and last is not None and is_a_denial(last):
            return _describe(last)
        if card is None and standing.open_review is not None:
            return describe_waiting(standing.open_review, standing.client.limite_atual)
        return why_not_more(standing, card)

    @staticmethod
    def _just_asks_why(text: str) -> bool:
        """ "Que palhaçada, por que não?" ainda é só um "por quê?". Com um valor, é outro pedido."""
        said = clean(text)
        if said and _JUST_WHY.fullmatch(said):
            return True
        return not scan(text).found and any(
            _WHY.search(clause) and _JUST_WHY.fullmatch(clause) for clause in clauses(text)
        )

    # ----------------------------------------------------------------- explicar

    async def _explain(self, turn: Turn) -> Reply:
        cpf, said = turn.session.customer, clean(turn.text)
        standing = await self._decisions.standing(cpf)
        if protocol := find_protocol(turn.text):
            decision: Decision | None = await self._decisions.get_decision(cpf, protocol)
        else:
            decision = _asked_about(said, await self._decisions.list_decisions(cpf))
        if decision is None:
            if about.asks_how_we_decide(turn.text):
                return _closing(about.describe("decide", turn.session.state), None)
            return self._nothing_on_record(standing)

        add_step("tool", t("trace.decision_record"), decision.protocol)
        wants_changes = _WHAT_CHANGES.search(said) is not None
        text = _describe(decision, only_changes=wants_changes)
        return _closing(text, self._way_forward(decision, standing))

    @staticmethod
    def _nothing_on_record(standing: CreditStanding) -> Reply:
        """Sem decisão gravada não há o que explicar. Dizemos isso e o que vale hoje."""
        text = t(
            "decision.none",
            limit=format_money(standing.client.limite_atual),
            score=standing.client.score,
            ceiling=format_money(standing.ceiling),
        )
        return _closing(text, interview_offer(standing))

    @staticmethod
    def _way_forward(decision: Decision, standing: CreditStanding) -> Offer | None:
        """Quem pediu a explicação de uma recusa já viu a contraproposta: a revisão vem antes."""
        if decision.kind != "limit_increase" or decision.outcome != "denied":
            return None
        return (
            review_offer(decision, standing) or counter_offer(standing) or interview_offer(standing)
        )

    # ---------------------------------------------------------------- acompanhar

    async def _status(self, turn: Turn) -> Reply:
        session = turn.session
        standing = await self._decisions.standing(session.customer)
        waiting = standing.open_review
        wants_out = _WITHDRAW.search(clean(turn.text)) is not None
        proposal = self._actions.open_action(session)
        if wants_out and proposal is not None:
            self._actions.reject(session, proposal.id)
            return Reply.done(t("action.rejected"))
        if protocol := find_protocol(turn.text):
            asked = await self._decisions.get_decision(session.customer, protocol)
            if not asked.is_open_review:
                return _closing(_describe_last(asked), None)
        if _gives_up(turn) and (raised := await self._raised_since(session.customer, waiting)):
            # O último assunto é o aumento que acabou de valer, e não um pedido mais antigo na fila.
            text = _headline(raised)
            if waiting is None:
                text = f"{t('decision.nothing_to_withdraw')} {text}"
            return _closing(text, _go_back_offer(raised))
        if waiting is not None:
            offer = withdraw_offer(waiting) if wants_out else None
            text = describe_waiting(waiting, standing.client.limite_atual)
            if HOW_LONG.search(clean(turn.text)):
                text = f"{text} {t('decision.no_deadline')}"
            return _closing(text, offer)
        if wants_out:
            return _closing(t("decision.nothing_to_withdraw"), None)
        if proposal is not None and proposal.type in _LIMIT_CARDS:
            return self._not_sent_yet(proposal)

        return _closing(await self._last_request(turn), None)

    async def _raised_since(self, cpf: str, waiting: Decision | None) -> Decision | None:
        """O aumento aprovado, se ele foi a última decisão: é ele que o cliente quer desfazer."""
        last = next(iter(await self._decisions.list_decisions(cpf)), None)
        if last is None or last.kind != "limit_increase" or last.outcome != "approved":
            return None
        older = waiting is not None and waiting.created_at > last.created_at
        return None if older or last.limit_before <= 0 else last

    async def _last_request(self, turn: Turn) -> str:
        decisions = await self._decisions.list_decisions(turn.session.customer)
        last = next((item for item in decisions if item.kind == "limit_increase"), None)
        return _describe_last(last) if last else t("decision.no_request")

    @staticmethod
    def _not_sent_yet(card: ProposedAction) -> Reply:
        """O pedido é o cartão na tela. "Você ainda não pediu nada" parecia negar o que se vê."""
        question = t("action.confirm", summary=describe_action(card))
        return Reply(question, action=card).saying(t("action.not_sent_yet"))

    async def _withdraw(self, turn: Turn) -> Reply:
        """Só um "sim" claro encerra o pedido. Um "ok", um palpite do modelo ou um "sim, espera" não."""
        if turn.offer is None:
            return await self._status(turn)
        # "Ok" também quer dizer "li", e aqui ele tirava o pedido da fila. Encerrar não tem volta.
        standing = await self._decisions.standing(turn.session.customer)
        limit = standing.client.limite_atual
        if not turn.explicit_yes:
            waiting = standing.open_review
            if waiting is None:
                return await self._status(turn)
            return _closing(describe_waiting(waiting, limit), withdraw_offer(waiting))
        closed = await self._reviews.withdraw(turn.session.customer, turn.offer.params["protocol"])
        text = t(
            "decision.withdrawn",
            requested=format_money(requested_amount(closed)),
            protocol=closed.protocol,
            limit=format_money(limit),
        )
        # A tela só para de esperar uma pessoa quando recebe este protocolo encerrado. O motivo que
        # vai junto diz que foi o cliente quem desistiu.
        return _closing(text, None, decision=closed)

    # -------------------------------------------------------------------- rever

    async def _request_review(self, turn: Turn) -> Reply:
        cpf = turn.session.customer
        standing = await self._decisions.standing(cpf)
        if standing.open_review is not None:
            text = describe_waiting(standing.open_review, standing.client.limite_atual)
            return _closing(text, None)
        card = self._actions.open_action(turn.session)
        if card is not None and card.expected_outcome == "pending_review":
            # "Quero que uma pessoa veja" é o que este cartão faz. Falta só confirmar.
            return self._not_sent_yet(card)

        reason = None
        offer = turn.offer if turn.offer and turn.offer.intent == "request_review" else None
        if offer and turn.plain_yes:
            protocol = offer.params["protocol"]
        elif offer and not _REVIEW.search(clean(turn.text)):
            # Nem um "sim" claro nem o pedido com as próprias palavras: quem leu um aceite aqui foi o
            # modelo, ou o cliente pôs uma condição. Pergunta de novo.
            denied = await self._decisions.get_decision(cpf, offer.params["protocol"])
            return _closing(_headline(denied), replace(offer, question=t("decision.offer_review")))
        else:
            # Quem pede com as próprias palavras já disse por quê. O analista lê a frase.
            reason = turn.text[:MAX_REASON_LENGTH]
            decisions = await self._decisions.list_decisions(cpf)
            protocol = find_protocol(turn.text) or self._last_denied(decisions, standing)
            if protocol is None and (reviewed := _last_kept_by_a_person(decisions)):
                requested = format_money(requested_amount(reviewed))
                text = t("decision.already_reviewed", requested=requested, protocol=reviewed.protocol)
                return _closing(text, counter_offer(standing))
            if protocol is not None and (is_question(turn.text) or _disagrees(turn.text)):
                # "Uma pessoa pode rever?" pergunta se dá, e "discordo" ainda não pede. Dá, e quem
                # decide pedir é o cliente.
                denied = await self._decisions.get_decision(cpf, protocol)
                question = t("decision.offer_review")
                offer = Offer("request_review", question, {"protocol": protocol})
                return _closing(_headline(denied), offer)
        if protocol is None:
            question = t("support.offer_human")
            return _closing(t("decision.nothing_to_review"), Offer("human_handoff", question))
        opened = await self._reviews.request_review(cpf, protocol, reason)
        text = t(
            "decision.review_opened",
            requested=format_money(requested_amount(opened)),
            protocol=opened.protocol,
            limit=format_money(standing.client.limite_atual),
        )
        return _closing(text, None, decision=opened)

    @staticmethod
    def _last_denied(decisions: Sequence[Decision], standing: CreditStanding) -> str | None:
        limit = standing.client.limite_atual
        return next(
            (
                item.protocol
                for item in decisions
                if item.can_request_review and requested_amount(item) > limit
            ),
            None,
        )


# ----------------------------------------------------------------------- escolher


def _go_back_offer(raised: Decision) -> Offer:
    question = t("decision.offer_go_back", before=format_money(raised.limit_before))
    return Offer("decrease_limit", question, {"amount": raised.limit_before})


def _last_kept_by_a_person(decisions: Sequence[Decision]) -> Decision | None:
    """O último pedido de aumento, se foi uma pessoa quem o recusou."""
    last = next((item for item in decisions if item.kind == "limit_increase"), None)
    by_a_person = last is not None and last.outcome == "denied" and last.analyst_reason is not None
    return last if by_a_person else None


def _asked_about(said: str, decisions: Sequence[Decision]) -> Decision | None:
    """De qual decisão a pergunta fala. A lista vem da mais nova para a mais antiga."""

    def latest(matches: Callable[[Decision], bool]) -> Decision | None:
        return next((item for item in decisions if matches(item)), None)

    def about_limit(item: Decision) -> bool:
        return item.kind != "interview"

    if _SCORE.search(said):
        return latest(lambda item: item.kind == "interview")
    if _DENIAL.search(said):
        return latest(
            lambda item: (
                item.outcome == "denied" and CLOSED_BY_CUSTOMER.isdisjoint(item.reason_codes)
            )
        ) or latest(lambda item: item.is_open_review)
    if _CHANGE.search(said):
        changed = latest(lambda item: item.limit_after != item.limit_before)
        return changed or latest(about_limit)
    return latest(about_limit)


# ----------------------------------------------------------------------- escrever


def _why(decision: Decision, reasons: Sequence[Reason]) -> list[str]:
    """Os motivos: os principais, onde a recusa precisa dizê-los, e a regra que os aplicou.

    Com eles na tela o score e o teto só explicam a conta. Nunca são o motivo.
    """
    if main := main_reasons(decision):
        return [main, " ".join(reason.text for reason in reasons)]
    return ["\n".join(f"- {reason.text}" for reason in reasons)]


def _is_the_word_of_a_person(decision: Decision) -> bool:
    """Uma pessoa recusou, em um país em que a recusa diz os motivos: o motivo é o texto dela."""
    names_reasons = country_for_version(decision.policy_version).names_reasons
    by_a_person = decision.outcome == "denied" and decision.decided_by == "analyst"
    return names_reasons and by_a_person


def _describe(decision: Decision, *, only_changes: bool = False) -> str:
    explanation = explain(decision)
    parts = [_headline(decision)]
    changes = [f"- {item.text}" for item in explanation.counterfactuals]
    if _is_the_word_of_a_person(decision) and not only_changes:
        return f"{parts[0]}\n\n{t('decision.analyst_reason', reason=decision.analyst_reason)}"
    if not (only_changes and changes):
        parts += _why(decision, explanation.reasons)
        if decision.kind == "interview" and decision.declaration is not None:
            moved = describe_score_change(
                decision.score_before,
                decision.score_after,
                decision.declaration.profile,
                policy_for_version(decision.policy_version),
            )
            parts.append(moved if decision.outcome == "scored" else "")
        if decision.analyst_reason:
            parts.append(t("decision.analyst_reason", reason=decision.analyst_reason))
    if changes:
        parts.append("\n".join([t("decision.what_changes"), *changes]))
    if main_reasons(decision):
        parts.append(t("decision.demo_notice"))
    return "\n\n".join(part for part in parts if part)


def _headline(decision: Decision) -> str:
    closed = not CLOSED_BY_CUSTOMER.isdisjoint(decision.reason_codes)
    return t(
        f"decision.headline.{decision.kind}",
        requested=format_money(decision.requested or 0),
        before=format_money(decision.limit_before),
        after=format_money(decision.limit_after),
        date=format_date(clock.date_here(decision.created_at)),
        protocol=decision.protocol,
        outcome=t("decision.closed" if closed else f"trace.outcome.{decision.outcome}"),
        score_before=decision.score_before,
        score_after=decision.score_after,
    )


def _describe_last(decision: Decision) -> str:
    """O fim de um pedido que já não está na fila, com o motivo de quem o encerrou."""
    text = _headline(decision)
    closed = next((code for code in decision.reason_codes if code in CLOSED_BY_CUSTOMER), None)
    if closed is not None:
        return f"{text} {t(f'policy.reason.{closed}')}"
    if decision.analyst_reason:
        return f"{text} {t('decision.analyst_reason', reason=decision.analyst_reason)}"
    if main := main_reasons(decision):
        return f"{text}\n\n{main}"
    if decision.outcome == "denied":
        return f"{text} {explain(decision).reasons[0].text}"
    return text


def _closing(text: str, offer: Offer | None, *, decision: Decision | None = None) -> Reply:
    if offer is not None:
        return Reply.done(text, offer=offer, decision=decision)
    if decision is not None:
        return Reply.done(text, decision=decision)
    return Reply.done(f"{text}\n\n{t('menu.anything_else')}")
