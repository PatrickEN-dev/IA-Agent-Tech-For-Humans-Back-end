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
    on_accepts: Callable[[str], bool] = lambda text: False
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

    def accepts(self, turn: Turn) -> bool:
        return self.on_accepts(turn.text)

    @staticmethod
    async def _run(session: Session, work: Awaitable[Reply]) -> Reply:
        """O código antigo escreve o estado direto na sessão; o motor espera o estado na `Reply`."""
        before = session.state
        reply = await work
        after = session.state
        if after is before:
            return reply
        session.state = before
        return replace(reply, state=reply.state or after)


def credit_flow(old: Orchestrator) -> Flow:
    return LegacyFlow(
        name="increase",
        agent=AgentType.CREDIT,
        intents=frozenset({"credit_limit", "request_increase"}),
        states=frozenset({State.CREDIT_FLOW, State.CREDIT_INCREASE_FLOW}),
        on_start=old.start_credit,
        on_message=old.handle_credit,
        on_accepts=old.states_a_limit,
        action_types=frozenset({"limit_increase", "limit_decrease"}),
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
