"""Os fluxos que ainda moram em `src/agents/orchestrator.py`, atrás do mesmo contrato dos novos.

Cada fluxo movido apaga daqui a sua função e entra no lugar dela na lista de `src/api/services.py`.
Quando não sobrar nenhuma, este arquivo e o orquestrador saem juntos.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace

from src.agents.orchestrator import STATE_PROMPTS, Orchestrator
from src.conversation.actions import ActionType
from src.conversation.flow import Flow, Reply, Turn
from src.conversation.session import AgentType, Session, State
from src.i18n import t


@dataclass(eq=False, kw_only=True)
class LegacyFlow(Flow):
    name: str
    states: frozenset[State]
    on_message: Callable[[Session, str], Awaitable[Reply]]
    on_start: Callable[[Session, str, str], Awaitable[Reply]] | None = None
    on_cancel: Callable[[Session], Reply] | None = None
    agent: AgentType = AgentType.TRIAGE
    intents: frozenset[str] = frozenset()
    action_types: frozenset[ActionType] = frozenset()

    async def start(self, turn: Turn) -> Reply:
        if self.on_start is None or turn.intent is None:
            raise RuntimeError(f"O fluxo {self.name} não abre por intenção")
        return await self._run(turn.session, self.on_start(turn.session, turn.intent, turn.text))

    async def handle(self, turn: Turn) -> Reply:
        return await self._run(turn.session, self.on_message(turn.session, turn.text))

    def prompt(self, session: Session) -> Reply:
        return Reply(t(STATE_PROMPTS[session.state]))

    def cancel(self, session: Session) -> Reply:
        return self.on_cancel(session) if self.on_cancel else super().cancel(session)

    @staticmethod
    async def _run(session: Session, work: Awaitable[Reply]) -> Reply:
        """O código antigo escreve o estado direto na sessão; o motor espera o estado na `Reply`.

        No login a sessão já é outra, com o estado certo, e não há o que desfazer.
        """
        before, was_signed_in = session.state, session.signed_in
        reply = await work
        after = session.state
        if after is before or session.signed_in != was_signed_in:
            return reply
        session.state = before
        return replace(reply, state=reply.state or after)


def auth_flow(old: Orchestrator) -> Flow:
    return LegacyFlow(
        name="auth",
        states=frozenset({State.COLLECTING_CPF, State.COLLECTING_BIRTHDATE}),
        on_message=old.handle_auth,
        on_cancel=lambda session: Reply(t(STATE_PROMPTS[session.state])),
    )


def signup_flow(old: Orchestrator) -> Flow:
    return LegacyFlow(
        name="signup",
        states=frozenset(
            {State.SIGNUP_NAME, State.SIGNUP_BIRTHDATE, State.SIGNUP_CPF, State.SIGNUP_CEP}
        ),
        on_message=old.handle_signup,
        on_cancel=old.cancel_signup,
    )


def interview_flow(old: Orchestrator) -> Flow:
    return LegacyFlow(
        name="interview",
        agent=AgentType.INTERVIEW,
        intents=frozenset({"interview"}),
        states=frozenset(
            {
                State.INTERVIEW_FLOW,
                State.INTERVIEW_INCOME,
                State.INTERVIEW_EMPLOYMENT,
                State.INTERVIEW_EXPENSES,
                State.INTERVIEW_DEPENDENTS,
                State.INTERVIEW_DEBTS,
                State.INTERVIEW_CONFIRM,
            }
        ),
        on_start=old.start_interview,
        on_message=old.handle_interview,
        action_types=frozenset({"profile_update"}),
    )
