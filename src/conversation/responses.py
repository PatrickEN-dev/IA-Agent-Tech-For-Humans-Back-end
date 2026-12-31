"""Da `Reply` de um fluxo para a sessão atualizada e o JSON que o cliente recebe.

É o único lugar que escreve na sessão o que a resposta mudou. Assim a resposta do turno e o
snapshot lido depois de um F5 dizem sempre a mesma coisa.
"""

from collections.abc import Iterable, Mapping

from src.config import get_settings
from src.conversation.actions import ActionDesk, describe_action
from src.conversation.flow import Flow, Reply, Turn
from src.conversation.session import Offer, Session, State, expected_answer
from src.country import country_of, get_country
from src.i18n import t
from src.models.chat_schemas import (
    ChatResponse,
    InsightView,
    MessageView,
    OfferView,
    ProposedActionView,
    SessionSnapshot,
    TraceView,
)
from src.models.credit_schemas import DecisionView
from src.models.schemas import RedirectAction
from src.observability.trace import TurnTrace, add_step, current_trace, decided_by
from src.services.insights import InsightService
from src.services.llm_service import LLMService

MENU_ACTIONS = ("consultar_limite", "solicitar_aumento", "cotacao_cambio", "atualizar_perfil")

# O nome que os clientes antigos conhecem para cada oferta.
_LEGACY_TARGETS = {
    "request_increase": "credit_increase",
    "credit_limit": "credit",
    "interview": "interview",
}


class Responder:
    def __init__(
        self, flows: Iterable[Flow], *, llm: LLMService, insights: InsightService
    ) -> None:
        flows = tuple(flows)
        self._by_name: Mapping[str, Flow] = {flow.name: flow for flow in flows}
        self._by_state = {state: flow for flow in flows for state in flow.states}
        self._llm = llm
        self._insights = insights

    async def respond(
        self, session: Session, reply: Reply, turn: Turn | None = None
    ) -> ChatResponse:
        signed_in_now = session.new_token is not None
        text = self._apply(session, reply)
        if reply.warm:
            text = await self._warm(session, text, turn)
        text = self._under_the_card(session, reply, text)
        if session.notice:
            text = f"{t(session.notice)}\n\n{text}"
            session.notice = None

        found = reply.insight
        # Quem entrou já pedindo alguma coisa recebe só a resposta dela, sem um convite por cima.
        busy = reply.action or reply.decision or session.offer
        if found is None and signed_in_now and session.cpf and not busy:
            found = await self._insights.for_customer(session.cpf)
        # Fica na mensagem: sem isto, a dica embaixo da resposta sumia depois de um F5.
        insight = (
            InsightView(code=found.code, message=found.message, action=found.action)
            if found
            else None
        )

        decision = DecisionView.of(reply.decision) if reply.decision else None
        trace = self._close_trace(turn, decision)
        message = session.add_message(
            "assistant", text, decision=decision, insight=insight, trace=trace
        )
        token, session.new_token = session.new_token, None
        return ChatResponse(
            **self._signals(session),
            message=text,
            message_id=message.id,
            decision=decision,
            insight=insight,
            trace=trace,
            token=token,
            redirect_suggestion=self._legacy_offer(session.offer),
        )

    def snapshot(self, session: Session) -> SessionSnapshot:
        return SessionSnapshot(
            **self._signals(session),
            messages=[
                MessageView(
                    id=message.id,
                    role=message.role,
                    content=message.content,
                    created_at=message.created_at,
                    locale=message.locale,
                    decision=message.decision,
                    insight=message.insight,
                    trace=message.trace,
                )
                for message in session.messages
            ],
        )

    @staticmethod
    def trace_rule(turn: Turn) -> None:
        """Mostra o que a regra leu e as palavras que decidiram."""
        decided_by("rule")
        intent = t(f"trace.intent.{turn.rules.intent}")
        terms = ", ".join(f'"{term}"' for term in turn.rules.terms)
        add_step("intent", t("trace.intent_rule"), f"{intent} ({terms})" if terms else intent)

    # ---------------------------------------------------------------- interno

    def _apply(self, session: Session, reply: Reply) -> str:
        """Leva a sessão para onde a resposta manda e devolve o texto com a pergunta do fim."""
        before = self._by_state.get(session.state)
        # Sem login não existe menu: quem atende antes dele devolve o cliente à pergunta em curso.
        if reply.state and (session.signed_in or reply.state is not State.AUTHENTICATED):
            session.state = reply.state
        ended = before if before and self._by_state.get(session.state) is not before else None
        if ended:
            session.flow_misses = 0
            if session.paused is None or session.paused.flow != ended.name:
                session.data.pop(ended.name, None)

        text = reply.text
        offer = reply.offer
        if resume := self._resume_offer(session, reply):
            offer, text = resume, _without_closing_question(text)
        session.offer = offer
        session.action_in_focus = reply.action is not None
        session.amount = reply.amount
        session.expects = reply.expects or (
            "yes_no" if offer or reply.action else expected_answer(session.state)
        )
        session.date_order = get_country().date_order(session.locale)
        return f"{text}\n\n{offer.question}" if offer and offer.question else text

    @staticmethod
    def _under_the_card(session: Session, reply: Reply, text: str) -> str:
        """Um cartão de limite em aberto acompanha toda resposta, até a que fala de outra coisa.

        O site o mostra no lugar do primeiro parágrafo. Sem os fatos ali, quem sumiria da tela é a
        resposta.
        """
        card = ActionDesk.open_action(session)
        if card is None or card.proposed is None or reply.action or reply.decision:
            return text
        facts = describe_action(card)
        return text if text.startswith(facts) else f"{facts}\n\n{text}"

    def _resume_offer(self, session: Session, reply: Reply) -> Offer | None:
        """Atendido o outro assunto, oferece voltar ao que ficou pela metade. Uma vez só.

        Uma resposta que já pergunta outra coisa no próprio texto ("Quer pedir um aumento?") fica
        com a pergunta dela: com duas no ar, o "sim" abriria a errada. A volta fica para depois.
        """
        paused = session.paused
        asks_in_text = reply.offer is not None and not reply.offer.question
        if (
            paused is None
            or paused.offered
            or reply.action
            or asks_in_text
            or session.state is not State.AUTHENTICATED
        ):
            return None
        paused.offered = True
        flow = self._by_name[paused.flow]
        question = t("flow.resume", flow=t(f"flow_label.{flow.name}"))
        return Offer(intent=paused.intent, question=question)

    async def _warm(self, session: Session, text: str, turn: Turn | None) -> str:
        if turn is None or not turn.text or turn.read_by_model:
            return text
        return await self._llm.with_opening(
            user_message=turn.text,
            technical_response=text,
            user_name=session.user_name,
            allow_llm=turn.began_signed_in,
        )

    def _signals(self, session: Session) -> dict:
        action = ActionDesk.open_action(session)
        return {
            "session_id": session.id,
            "revision": session.revision,
            "state": session.state.value,
            "authenticated": session.signed_in,
            "locale": session.locale,
            "country": session.country,
            "currency": country_of(session.country).currency,
            "date_order": session.date_order,
            "user_name": session.first_name,
            "account": session.account,
            "current_agent": session.agent.value,
            "available_actions": self._available_actions(session),
            "expects": session.expects,
            "pending_offer": OfferView(intent=session.offer.intent) if session.offer else None,
            "proposed_action": (
                ProposedActionView.model_validate(action, from_attributes=True) if action else None
            ),
        }

    def _available_actions(self, session: Session) -> list[str]:
        if not session.signed_in:
            return ["autenticar"]
        in_flow = session.state in self._by_state
        return ["cancelar", *MENU_ACTIONS] if in_flow else list(MENU_ACTIONS)

    @staticmethod
    def _legacy_offer(offer: Offer | None) -> RedirectAction | None:
        target = _LEGACY_TARGETS.get(offer.intent) if offer else None
        if offer is None or target is None:
            return None
        return RedirectAction(
            should_redirect=True, target_agent=target, suggested_action=offer.intent
        )

    @staticmethod
    def _close_trace(turn: Turn | None, decision: DecisionView | None) -> TraceView | None:
        trace = current_trace()
        if trace is None:
            return None
        if any(step.kind == "policy" for step in trace.steps):
            # A prévia que abriu a proposta também foi conta da política.
            trace.policy_version = get_country().policy.version
        if decision is not None:
            trace.policy_version = decision.policy_version
            outcome = t(f"trace.outcome.{decision.outcome}")
            trace.add_step("policy", t("trace.policy"), f"{decision.rule_id}: {outcome}")
        _explain_silence(trace, identity=turn is not None and not turn.began_signed_in)
        trace.close()
        settings = get_settings()
        shown = settings.demo_mode and settings.trace_public
        return TraceView.model_validate(trace.to_dict()) if shown else None


def _without_closing_question(text: str) -> str:
    """Tira o "mais alguma coisa?" do fim, quando outra pergunta vai no lugar."""
    return text.removesuffix(t("menu.anything_else")).rstrip()


def _explain_silence(trace: TurnTrace, *, identity: bool) -> None:
    """Quando o modelo ou a guarda não rodaram, o trace diz por quê."""
    kinds = {step.kind for step in trace.steps}
    if "llm" not in kinds:
        reason = "identity" if identity else "not_needed"
        trace.add_step("llm", t("trace.llm"), t(f"trace.skipped.{reason}"), status="skipped")
    if "guard" not in kinds:
        trace.add_step("guard", t("trace.guard"), t("trace.guard_not_needed"), status="skipped")
