"""Unidade de trabalho do crédito: o que muda junto, ou não muda.

Uma decisão mexe no cliente e na trilha de auditoria. Eram duas transações, e quando a segunda
falhava o limite já tinha subido sem registro, com o cliente avisado de que tinha dado errado.
Aqui as duas escritas vivem em uma transação só.

A concorrência é resolvida por versão, não por trava de processo: cada decisão lê o cliente,
decide e grava com `WHERE version = :lida`. Se outra decisão passou na frente, nenhuma linha
muda e o trabalho recomeça do estado novo. Funciona igual em SQLite e em Postgres, onde o
`FOR UPDATE` só evita tentativas à toa.
"""

import asyncio
import logging
import random
from collections.abc import Awaitable, Callable
from dataclasses import replace
from decimal import Decimal
from typing import TypeVar

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from src.db.models import ClientModel, LimitRequestModel, ScoreEventModel
from src.db.repositories import (
    fetch_decisions,
    fetch_score_events,
    to_client,
    to_score_event,
)
from src.db.session import session_scope
from src.models.domain import Client, Decision, ScoreEvent
from src.utils.cpf import mask_cpf, strip_cpf
from src.utils.exceptions import ConcurrentUpdate

logger = logging.getLogger(__name__)

T = TypeVar("T")

# Um cliente de verdade não manda vinte decisões ao mesmo tempo. Chegar aqui é defeito ou
# abuso, e desistir com um erro claro é melhor que insistir para sempre.
MAX_ATTEMPTS = 20
_BACKOFF_SECONDS = 0.01


class StaleClient(Exception):
    """Outra decisão do mesmo cliente foi gravada depois da nossa leitura."""


class CreditUnit:
    """As operações disponíveis dentro de uma transação de crédito."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    # --------------------------------------------------------------- leitura

    async def client(self, cpf: str, *, for_update: bool = True) -> Client | None:
        stmt = select(ClientModel).where(ClientModel.cpf == strip_cpf(cpf))
        if for_update:
            stmt = stmt.with_for_update()
        row = (await self._session.scalars(stmt)).first()
        return to_client(row) if row else None

    async def score_events(self, cpf: str) -> list[ScoreEvent]:
        return await fetch_score_events(self._session, cpf)

    async def decision_by_key(self, cpf: str, key: str) -> Decision | None:
        return await self._one(cpf, LimitRequestModel.idempotency_key == key)

    async def decision_by_protocol(self, cpf: str, protocol: str) -> Decision | None:
        return await self._one(cpf, LimitRequestModel.protocol == protocol.strip().upper())

    async def open_review(self, cpf: str) -> Decision | None:
        return await self._one(cpf, LimitRequestModel.status_pedido == "pending_review")

    async def _one(self, cpf: str, *where) -> Decision | None:  # type: ignore[no-untyped-def]
        owner = LimitRequestModel.cpf_cliente == strip_cpf(cpf)
        found = await fetch_decisions(self._session, owner, *where, limit=1)
        return found[0] if found else None

    # --------------------------------------------------------------- escrita

    async def save_client(
        self, client: Client, *, limit: Decimal | None = None, score: int | None = None
    ) -> Client:
        """Grava só se ninguém decidiu nada sobre este cliente desde a leitura.

        Toda decisão passa por aqui, mesmo a que não muda limite nem score: é a subida da
        versão que põe as decisões de um cliente em fila.
        """
        changed = replace(
            client,
            limite_atual=client.limite_atual if limit is None else limit,
            score=client.score if score is None else score,
            version=client.version + 1,
        )
        result = await self._session.execute(
            update(ClientModel)
            .where(ClientModel.cpf == client.cpf, ClientModel.version == client.version)
            .values(
                limite_atual=changed.limite_atual,
                score=changed.score,
                version=changed.version,
            )
            .execution_options(synchronize_session=False)
        )
        if result.rowcount != 1:  # type: ignore[attr-defined]
            raise StaleClient(mask_cpf(client.cpf))
        return changed

    async def add_score_event(self, event: ScoreEvent) -> ScoreEvent:
        row = ScoreEventModel(
            cpf_cliente=event.cpf_cliente,
            score_anterior=event.score_anterior,
            score_novo=event.score_novo,
            origem=event.origem,
            criado_em=event.criado_em,
            declared_income=event.profile.renda_mensal,
            declared_expenses=event.profile.despesas,
            employment_type=event.profile.tipo_emprego,
            dependents=event.profile.num_dependentes,
            has_debts=event.profile.tem_dividas,
            interview_score=event.interview_score,
            scored=event.scored,
            flags=list(event.flags),
        )
        self._session.add(row)
        await self._session.flush()
        return to_score_event(row)

    async def add_decision(self, decision: Decision) -> Decision:
        self._session.add(
            LimitRequestModel(
                protocol=decision.protocol,
                cpf_cliente=decision.cpf,
                kind=decision.kind,
                data_hora_solicitacao=decision.created_at,
                limite_atual=decision.limit_before,
                limit_after=decision.limit_after,
                novo_limite_solicitado=decision.requested,
                status_pedido=decision.outcome,
                policy_version=decision.policy_version,
                rule_id=decision.rule_id,
                reason_codes=list(decision.reason_codes),
                ceiling=decision.ceiling,
                score_before=decision.score_before,
                score_after=decision.score_after,
                base_score=decision.base_score,
                score_event_id=decision.declaration_id,
                declaration_flags=list(decision.declaration.flags) if decision.declaration else [],
                origin=decision.origin,
                idempotency_key=decision.idempotency_key,
                decided_by=decision.decided_by,
                decided_at=decision.decided_at,
                analyst_reason=decision.analyst_reason,
                customer_reason=decision.customer_reason,
            )
        )
        await self._session.flush()
        return decision

    async def move_decision(self, before: Decision, after: Decision) -> None:
        """Muda o desfecho de uma decisão, se ele ainda for o que lemos.

        Se não for, a transação recomeça, e na releitura quem chamou vê o desfecho novo.

        Só o que a análise humana pode mudar é gravado. Score, teto e regra ficam como eram:
        são o retrato do momento em que a política respondeu.
        """
        result = await self._session.execute(
            update(LimitRequestModel)
            .where(
                LimitRequestModel.protocol == before.protocol,
                LimitRequestModel.cpf_cliente == before.cpf,
                LimitRequestModel.status_pedido == before.outcome,
            )
            .values(
                status_pedido=after.outcome,
                limite_atual=after.limit_before,
                limit_after=after.limit_after,
                reason_codes=list(after.reason_codes),
                decided_by=after.decided_by,
                decided_at=after.decided_at,
                analyst_reason=after.analyst_reason,
                customer_reason=after.customer_reason,
            )
            .execution_options(synchronize_session=False)
        )
        if result.rowcount != 1:  # type: ignore[attr-defined]
            raise StaleClient(mask_cpf(before.cpf))


async def run_credit_unit(work: Callable[[CreditUnit], Awaitable[T]]) -> T:
    """Roda `work` em uma transação e recomeça do zero quando perde uma corrida.

    `IntegrityError` também recomeça: é a mesma chave de idempotência ou um segundo pedido em
    análise chegando junto, e na volta a leitura encontra o que o outro gravou. Pode ser ainda
    um protocolo sorteado que já existia, e na volta sai outro.
    """
    last_error: Exception | None = None
    for attempt in range(MAX_ATTEMPTS):
        try:
            async with session_scope() as session:
                return await work(CreditUnit(session))
        except (StaleClient, IntegrityError) as exc:
            last_error = exc
            logger.info("Decisao concorrente, tentativa %s (%s)", attempt + 1, type(exc).__name__)
            await asyncio.sleep(random.uniform(0, _BACKOFF_SECONDS * (attempt + 1)))
    raise ConcurrentUpdate from last_error
