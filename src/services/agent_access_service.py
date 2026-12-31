"""O acesso que o cliente dá ao assistente dele, e o que esse assistente pode pedir.

A regra que segura tudo: quem tem o token lê e propõe, e só quem tem a sessão do chat confirma. O
token não abre a conversa, não aparece nas rotas dela, e a única coisa que ele escreve é uma
proposta em memória, que o cliente aceita ou não pelo mesmo cartão de sempre.

O acesso vive dentro de uma conversa identificada. Sair, trocar de persona, recomeçar a
demonstração ou deixar a sessão vencer o derrubam, sem ninguém precisar lembrar de revogar.

É uma autenticação de demonstração, com um token fixo no cabeçalho, e não OAuth.
"""

import hashlib
import logging
import math
import secrets
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from decimal import Decimal

from src.config import Settings, get_settings
from src.conversation.actions import ActionDesk, ProposedAction, describe_action
from src.conversation.flow import Reply
from src.conversation.responses import Responder
from src.conversation.session import Session, SessionStore
from src.country import policy_for
from src.db.agent_repository import AgentAccessRepository
from src.i18n import t, use_locale
from src.models.domain import AgentAccess, AgentCall, AgentCallOutcome
from src.observability.trace import add_step, start_trace
from src.services.decision_service import DecisionService, IncreasePreview
from src.utils import clock
from src.utils.exceptions import DomainError
from src.utils.formatting import format_money
from src.utils.logging_config import request_id_var
from src.utils.rate_window import RateWindow, parse_rule

logger = logging.getLogger(__name__)

# O prefixo deixa um token vazado reconhecível para quem procura segredos em código e em log.
TOKEN_PREFIX = "bagil_"
_TOKEN_LENGTH = len(TOKEN_PREFIX) + 43
_CALLS_SHOWN = 20


class AgentRefusal(DomainError):
    """Uma regra impediu o assistente. O texto vai para ele e, por ele, para o cliente."""

    status_code = 409

    @property
    def message(self) -> str:
        return t(f"agent_access.refused.{self.code}", **self.params)


class InvalidAccess(AgentRefusal):
    code = "invalid_access"
    status_code = 401


class TooManyCalls(AgentRefusal):
    code = "too_many_calls"
    status_code = 429


class TooManyProposals(AgentRefusal):
    code = "too_many_proposals"
    status_code = 429


class AboveMaximum(AgentRefusal):
    code = "above_maximum"


class CustomerIsDeciding(AgentRefusal):
    code = "customer_is_deciding"


class ReviewInProgress(AgentRefusal):
    code = "review_in_progress"


class NothingToRaise(AgentRefusal):
    code = "nothing_to_raise"


class WouldBeDenied(AgentRefusal):
    code = "would_be_denied"


class DependentsNotAsked(AgentRefusal):
    """A conta é de um país em que o banco não pergunta por dependentes."""

    code = "dependents_not_asked"
    status_code = 422


@dataclass(frozen=True)
class Caller:
    """Quem está chamando: o acesso e a conversa viva em que ele foi criado."""

    access: AgentAccess
    session: Session

    @property
    def cpf(self) -> str:
        return self.access.cpf


@dataclass(frozen=True)
class AccessStatus:
    access: AgentAccess
    # Quando a conversa vence se o cliente não disser mais nada. O acesso acaba com ela.
    expires_at: datetime
    calls: list[AgentCall]


def _digest(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


class AgentAccessService:
    def __init__(
        self,
        store: SessionStore,
        decisions: DecisionService,
        actions: ActionDesk,
        responder: Responder,
        *,
        repository: AgentAccessRepository | None = None,
        settings: Settings | None = None,
    ) -> None:
        self._settings = settings or get_settings()
        self._store = store
        self._decisions = decisions
        self._actions = actions
        self._responder = responder
        self._repository = repository or AgentAccessRepository()
        self._calls = RateWindow(*parse_rule(self._settings.rate_limit_agent))
        # Por cliente, e não por token: criar outro acesso não zera a conta do dia.
        self._proposals = RateWindow(*parse_rule(self._settings.rate_limit_agent_proposals))

    # ---------------------------------------------------------------- o cliente, no app

    async def grant(self, session: Session, cpf: str, max_amount: Decimal) -> tuple[str, AccessStatus]:
        """Cria o acesso desta conversa, no lugar do que houvesse. O token só existe aqui."""
        token = TOKEN_PREFIX + secrets.token_urlsafe(32)
        async with session.lock:
            # Na espera pela vez, o visitante pode ter saído ou trocado de conta.
            if session.cpf != cpf:
                raise InvalidAccess()
            access = await self._repository.replace(
                token_hash=_digest(token),
                cpf=cpf,
                session_key=_digest(session.id),
                max_amount=max_amount,
                expires_at=clock.now_utc() + timedelta(minutes=self._settings.session_max_minutes),
            )
            self._withdraw_proposal(session)
        logger.info("Acesso de assistente externo criado")
        return token, await self._status(access, session)

    async def status(self, session: Session) -> AccessStatus | None:
        access = await self._repository.by_session(_digest(session.id))
        return await self._status(access, session) if access else None

    async def suggested_maximum(self, cpf: str) -> Decimal | None:
        """O maior aumento que passaria hoje: aprovado na hora ou, no teto, analisado por uma pessoa.

        A tela sugeria R$ 5.000 a todos. Para quem já tem R$ 8.000 de limite, o acesso nascia sem poder
        pedir nada: até ali não havia o que aumentar, e acima dali era recusado.
        """
        standing = await self._decisions.standing(cpf)
        if standing.best_offer is not None:
            return standing.best_offer
        review_limit = policy_for(standing.client.country).review_limit(standing.client.score)
        # Um limite que um analista já levou ao fim da faixa de análise não tem mais para onde subir.
        if review_limit is None or review_limit <= standing.client.limite_atual:
            return None
        return review_limit

    async def revoke(self, session: Session) -> None:
        """Vale na hora, até para uma chamada em andamento. O pedido que esperava some junto."""
        await self._repository.revoke(_digest(session.id))
        async with session.lock:
            self._withdraw_proposal(session)
        logger.info("Acesso de assistente externo revogado")

    async def _status(self, access: AgentAccess, session: Session) -> AccessStatus:
        left = timedelta(seconds=self._store.seconds_left(session))
        calls = await self._repository.list_calls(access, _CALLS_SHOWN)
        return AccessStatus(access, (clock.now_utc() + left).replace(microsecond=0), calls)

    @staticmethod
    def _withdraw_proposal(session: Session) -> None:
        if session.action is not None and session.action.origin == "external_agent":
            session.action = None
            session.action_in_focus = False
            session.revision += 1

    # ---------------------------------------------------------------- o assistente, por MCP

    async def authenticate(self, token: str) -> Caller | None:
        """De quem é este token, ou `None` se ele não vale: errado, revogado, vencido ou órfão."""
        # O que nem tem cara de token não custa uma consulta ao banco.
        if len(token) != _TOKEN_LENGTH or not token.startswith(TOKEN_PREFIX):
            return None
        return await self._caller(_digest(token))

    async def _caller(self, token_hash: str) -> Caller | None:
        access = await self._repository.by_token(token_hash)
        if access is None:
            return None
        for session in self._store.of_customer(access.cpf):
            if _digest(session.id) == access.session_key:
                return Caller(access, session)
        return None

    def spend_call(self, caller: Caller) -> None:
        """Conta uma chamada deste minuto, ou levanta `TooManyCalls`."""
        wait = self._calls.hit(caller.access.token_hash)
        if wait > 0:
            raise TooManyCalls(seconds=math.ceil(wait))

    async def record_call(self, caller: Caller, tool: str, outcome: AgentCallOutcome) -> None:
        try:
            await self._repository.add_call(caller.access, tool, outcome)
        except Exception:
            # A chamada já aconteceu. Trocar a resposta dela por este erro não a desfaz.
            logger.exception("Chamada do assistente externo ficou sem registro")

    def waiting_proposal(self, caller: Caller) -> ProposedAction | None:
        """O pedido do assistente que o cliente ainda não respondeu. O do chat não é da conta dele."""
        action = self._actions.open_action(caller.session)
        return action if action and action.origin == "external_agent" else None

    async def propose_increase(self, caller: Caller, amount: Decimal) -> ProposedAction:
        """Deixa um pedido de aumento esperando o cliente. Não grava decisão nenhuma.

        Um pedido que a política recusaria volta como recusa para o assistente e não chega ao
        cliente: registrar uma negativa no histórico dele também seria agir sem ele.
        """
        access, session = caller.access, caller.session
        if amount > access.max_amount:
            raise AboveMaximum(maximum=format_money(access.max_amount))
        async with session.lock:
            if await self._caller(access.token_hash) is None:
                raise InvalidAccess()
            open_action = self._actions.open_action(session)
            if open_action is not None and open_action.origin != "external_agent":
                # O cartão que o cliente abriu não é trocado por um que ele não pediu.
                raise CustomerIsDeciding()
            preview = await self._checked_preview(access.cpf, amount)
            approved = preview.evaluation.outcome == "approved"
            if self._proposals.hit(access.cpf) > 0:
                raise TooManyProposals()
            action = self._actions.propose(
                session,
                "limit_increase",
                current=preview.limit_before,
                proposed=preview.requested,
                # Uma recusa ou um valor já coberto não passam da linha de cima.
                expected_outcome="approved" if approved else "pending_review",
                origin="external_agent",
            )
            await self._tell_the_customer(session, action)
        return action

    async def _checked_preview(self, cpf: str, amount: Decimal) -> IncreasePreview:
        """O que a confirmação daria, ou a recusa que vale a pena dizer antes de incomodar alguém."""
        preview = await self._decisions.preview_increase(cpf, amount)
        evaluation = preview.evaluation
        if evaluation.outcome == "already_covered":
            raise NothingToRaise(current=format_money(preview.limit_before))
        if evaluation.outcome == "denied":
            raise WouldBeDenied(
                requested=format_money(amount), ceiling=format_money(evaluation.ceiling)
            )
        if evaluation.outcome == "pending_review":
            waiting = (await self._decisions.standing(cpf)).open_review
            if waiting is not None:
                raise ReviewInProgress(protocol=waiting.protocol)
        return preview

    async def _tell_the_customer(self, session: Session, action: ProposedAction) -> None:
        """Põe o pedido na conversa, com a sessão já trancada.

        `Reply.action` fica vazio de propósito. Ele diria que a última pergunta foi "confirma?", e
        um "sim" que o cliente estava escrevendo para outra coisa aprovaria o pedido de um terceiro
        que ele nem viu. Assim o botão funciona, e o "sim" digitado recebe a pergunta antes.
        """
        # A oferta em aberto continua valendo: o cliente ainda não respondeu a ela.
        offer = replace(session.offer, question="") if session.offer else None
        with (
            use_locale(session.locale),
            start_trace(request_id=request_id_var.get(), locale=session.locale),
        ):
            add_step("tool", t("agent_access.trace"), describe_action(action))
            text = t("agent_access.proposal", summary=describe_action(action))
            await self._responder.respond(session, Reply(text, offer=offer))
