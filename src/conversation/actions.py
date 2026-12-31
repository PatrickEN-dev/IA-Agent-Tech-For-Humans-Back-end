"""Propor, confirmar, executar uma vez.

Nada que muda crédito acontece porque uma frase pareceu um pedido. O fluxo monta uma proposta, o
cliente lê e confirma, e só então a decisão é tomada. O id da proposta é a chave de idempotência
no banco: botão clicado cinco vezes, reenvio e "sim" repetido dão a mesma decisão.

Existe uma proposta aberta por sessão. Uma nova substitui a anterior, e a substituída não pode
mais ser confirmada: o cartão antigo na tela não vale um pedido que o cliente já refez.
"""

import re
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Literal

from src.config import get_settings
from src.conversation.session import Session
from src.country import BRAZIL, CountryCode, Currency, country_of
from src.i18n import t
from src.models.domain import Decision, Origin
from src.nlu import lexicon
from src.policy.credit_policy import FinancialProfile
from src.services.decision_service import DecisionResult, DecisionService, InterviewResult
from src.utils import clock
from src.utils.exceptions import DomainError
from src.utils.formatting import format_money

ActionType = Literal["limit_increase", "limit_decrease", "profile_update"]
ExpectedOutcome = Literal["approved", "pending_review", "denied"]

# A intenção que refaz cada proposta com outro valor ("na verdade, 9 mil").
ACTION_INTENT: dict[ActionType, str] = {
    "limit_increase": "request_increase",
    "limit_decrease": "decrease_limit",
    "profile_update": "interview",
}


def _echo(verbs: str, noun: str) -> re.Pattern[str]:
    return re.compile(
        rf"(?:(?:pode|quero|please|you can|i want to) )?(?:{verbs})"
        r"(?: (?:it|(?:(?:o|the) )?(?:(?:meu|my) )?limite?))?"
        rf"|(?:(?:eu|i) )?(?:quero|confirmo|aceito|confirm|want|accept) (?:(?:o|a|esse|essa|the|this) )?(?:{noun})"
    )


# O que o cliente pode repetir do cartão junto do "sim". O verbo contrário fica de fora: "sim, reduz"
# em um pedido de aumento diz que alguém entendeu errado.
ACTION_ECHO: dict[ActionType, re.Pattern[str]] = {
    "limit_increase": _echo(lexicon.RAISE_VERBS, "aumento|increase"),
    "limit_decrease": _echo(lexicon.LOWER_VERBS, "reducao|decrease|reduction"),
}

_SETTLED_KEPT = 20


@dataclass(frozen=True)
class ProposedAction:
    id: str
    type: ActionType
    cpf: str
    expires_at: datetime
    # O limite que o cliente está vendo. Se ele mudar antes da confirmação, nada é gravado.
    current: Decimal | None = None
    proposed: Decimal | None = None
    expected_outcome: ExpectedOutcome | None = None
    origin: Origin = "chat"
    # Só em `profile_update`: as respostas da entrevista.
    profile: FinancialProfile | None = None
    country: CountryCode = BRAZIL.code

    @property
    def currency(self) -> Currency:
        return country_of(self.country).currency

    @property
    def limits(self) -> tuple[Decimal, Decimal]:
        """O limite de hoje e o proposto, em uma proposta que muda o limite."""
        if self.current is None or self.proposed is None:
            raise ValueError(f"Uma proposta de {self.type} não tem valores de limite")
        return self.current, self.proposed

    @property
    def answers(self) -> FinancialProfile:
        """As respostas da entrevista, em uma proposta de perfil."""
        if self.profile is None:
            raise ValueError(f"Uma proposta de {self.type} não tem respostas de entrevista")
        return self.profile

    @property
    def expired(self) -> bool:
        return clock.now_utc() >= self.expires_at


@dataclass(frozen=True)
class Settled:
    """Uma ação confirmada e a decisão que ela rendeu."""

    action: ProposedAction
    result: DecisionResult | InterviewResult

    @property
    def decision(self) -> Decision:
        return self.result.decision


class ActionGone(DomainError):
    """O id não é de uma proposta que ainda possa ser confirmada."""

    code = "action_gone"
    status_code = 409


class ActionAlreadyDone(DomainError):
    """Recusar uma proposta que já foi confirmada não desfaz nada, e o cliente precisa saber."""

    code = "action_already_done"
    status_code = 409


class ActionExpired(DomainError):
    code = "action_expired"
    status_code = 409

    def __init__(self, action: ProposedAction) -> None:
        super().__init__()
        self.action = action


class ActionDesk:
    def __init__(self, decisions: DecisionService | None = None) -> None:
        self._decisions = decisions or DecisionService()

    def propose(
        self,
        session: Session,
        type: ActionType,
        *,
        current: Decimal | None = None,
        proposed: Decimal | None = None,
        expected_outcome: ExpectedOutcome | None = None,
        profile: FinancialProfile | None = None,
        origin: Origin = "chat",
    ) -> ProposedAction:
        """Abre uma proposta na sessão, no lugar da que estivesse aberta. Não grava nada."""
        if session.cpf is None:
            raise ValueError("Uma proposta precisa de um cliente identificado")
        session.action = ProposedAction(
            id=secrets.token_urlsafe(16),
            type=type,
            cpf=session.cpf,
            current=current,
            proposed=proposed,
            expected_outcome=expected_outcome,
            profile=profile,
            origin=origin,
            country=session.country,
            expires_at=clock.now_utc() + timedelta(minutes=get_settings().action_ttl_minutes),
        )
        return session.action

    @staticmethod
    def open_action(session: Session) -> ProposedAction | None:
        """A proposta que ainda pode ser confirmada."""
        action = session.action
        return action if action and not action.expired else None

    async def confirm(self, session: Session, action_id: str) -> Settled:
        """Executa a proposta, uma vez. Chame com a sessão trancada.

        Levanta `ActionGone`, `ActionExpired` ou `LimitChanged`, sempre sem gravar nada. A proposta
        só sai da sessão depois de executada: se o banco cair no meio, o cliente pode repetir, e a
        chave garante que a repetição não some à primeira.
        """
        done = session.settled.get(action_id)
        if done is not None:
            return await self._execute(done)

        action = session.action
        if action is None or action.id != action_id:
            raise ActionGone()
        if action.expired:
            session.action = None
            raise ActionExpired(action)
        settled = await self._execute(action)
        session.action = None
        session.settled[action.id] = action
        while len(session.settled) > _SETTLED_KEPT:
            del session.settled[next(iter(session.settled))]
        return settled

    @staticmethod
    def reject(session: Session, action_id: str) -> None:
        if action_id in session.settled:
            raise ActionAlreadyDone()
        if session.action is None or session.action.id != action_id:
            raise ActionGone()
        session.action = None

    async def renew(self, session: Session, action: ProposedAction) -> ProposedAction | None:
        """A mesma proposta com os números de agora, ou `None` se ela já não faz sentido.

        Refaz a conta em vez de só esticar o prazo: o que mudou no meio pode ter transformado uma
        aprovação em recusa, e o cartão diria o contrário.
        """
        session.action = None
        if action.cpf != session.cpf:
            return None
        if action.proposed is None:
            return self.propose(
                session, action.type, profile=action.profile, origin=action.origin
            )
        if action.type == "limit_increase":
            preview = await self._decisions.preview_increase(action.cpf, action.proposed)
            current, outcome = preview.limit_before, preview.evaluation.outcome
        else:
            current = (await self._decisions.standing(action.cpf)).client.limite_atual
            outcome = "approved" if action.proposed < current else "already_covered"
        if outcome not in ("approved", "pending_review"):
            return None
        return self.propose(
            session,
            action.type,
            current=current,
            proposed=action.proposed,
            expected_outcome=outcome,
            origin=action.origin,
        )

    async def _execute(self, action: ProposedAction) -> Settled:
        if action.type == "profile_update":
            interview = await self._decisions.apply_interview(
                action.cpf, action.answers, idempotency_key=action.id, origin=action.origin
            )
            return Settled(action, interview)
        apply = (
            self._decisions.apply_increase
            if action.type == "limit_increase"
            else self._decisions.apply_decrease
        )
        current, proposed = action.limits
        decision = await apply(
            action.cpf,
            proposed,
            idempotency_key=action.id,
            origin=action.origin,
            expected_limit=current,
        )
        return Settled(action, decision)


def describe_profile(profile: FinancialProfile) -> str:
    """As respostas da entrevista, uma por linha, como serão gravadas."""
    return t(
        "interview.summary",
        income=format_money(profile.renda_mensal),
        employment=t(f"employment.{profile.tipo_emprego}"),
        expenses=format_money(profile.despesas),
        dependents=profile.num_dependentes,
        debts=t("interview.yes" if profile.tem_dividas else "interview.no"),
    )


def describe_action(action: ProposedAction) -> str:
    """O que será feito se o cliente confirmar. Ele lê o que confirma, sem precisar lembrar."""
    if action.profile is not None:
        return t("action.summary.profile_update", answers=describe_profile(action.profile))
    # Quem confirma isto não ganha um aumento, e sim um pedido na fila de uma pessoa.
    review = action.expected_outcome == "pending_review"
    current, proposed = action.limits
    return t(
        "action.summary.limit_increase_review" if review else f"action.summary.{action.type}",
        current=format_money(current),
        proposed=format_money(proposed),
    )


def describe_decision(decision: Decision) -> str:
    """O resultado de uma ação confirmada, para o fluxo que não tem um texto melhor."""
    return t(
        f"action.result.{decision.outcome}",
        before=format_money(decision.limit_before),
        after=format_money(decision.limit_after),
        score_before=decision.score_before,
        score_after=decision.score_after,
        protocol=decision.protocol,
    )
