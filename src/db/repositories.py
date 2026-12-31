"""Repositórios: leitura e escrita simples, cada método na sua própria transação.

Fora de `src/db` ninguém conhece SQLAlchemy. O que muda limite, score ou uma decisão não está
aqui: precisa gravar várias coisas juntas ou nenhuma, e vive em `unit_of_work.py`.
"""

import logging
from collections.abc import Sequence
from dataclasses import replace
from datetime import datetime
from typing import Any

from sqlalchemy import ColumnElement, CursorResult, Result, delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from src.country import CountryCode
from src.country.document import document_key, mask_document
from src.db.models import (
    ClientModel,
    LimitRequestModel,
    ScoreEventModel,
)
from src.db.session import session_scope
from src.models.domain import Client, Decision, ScoreEvent
from src.policy.credit_policy import (
    Declaration,
    FinancialProfile,
)
from src.utils import clock
from src.utils.cpf import strip_cpf

logger = logging.getLogger(__name__)

SANDBOX_ORIGIN = "sandbox"


class ClientAlreadyExists(Exception):
    """O CPF (ou a sessão, no caso de uma cópia de persona) já tem um cliente."""


def rows_changed(result: Result[Any]) -> int:
    """Quantas linhas um UPDATE ou DELETE tocou. A sessão promete menos do que devolve neles."""
    assert isinstance(result, CursorResult)
    return result.rowcount


# --------------------------------------------------------------- conversões


def to_client(row: ClientModel) -> Client:
    return Client(
        cpf=row.cpf,
        nome=row.nome,
        data_nascimento=row.data_nascimento,
        score=row.score,
        limite_atual=row.limite_atual,
        email=row.email,
        cidade=row.cidade,
        uf=row.uf,
        cep=row.cep,
        origem=row.origem,
        is_demo_persona=row.is_demo_persona,
        base_score=row.base_score,
        version=row.version,
        persona_cpf=row.persona_cpf,
        country=row.country,
        created_at=row.criado_em,
    )


def _client_row(client: Client) -> ClientModel:
    return ClientModel(
        cpf=document_key(client.cpf),
        nome=client.nome,
        data_nascimento=client.data_nascimento,
        score=client.score,
        base_score=client.base_score,
        limite_atual=client.limite_atual,
        email=client.email,
        cidade=client.cidade,
        uf=client.uf,
        cep=strip_cpf(client.cep) if client.cep else None,
        origem=client.origem,
        is_demo_persona=client.is_demo_persona,
        persona_cpf=client.persona_cpf,
        country=client.country,
    )


def to_score_event(row: ScoreEventModel) -> ScoreEvent:
    return ScoreEvent(
        id=row.id,
        cpf_cliente=row.cpf_cliente,
        score_anterior=row.score_anterior,
        score_novo=row.score_novo,
        origem=row.origem,
        criado_em=row.criado_em,
        profile=FinancialProfile(
            renda_mensal=row.declared_income,
            tipo_emprego=row.employment_type,
            despesas=row.declared_expenses,
            num_dependentes=row.dependents,
            tem_dividas=row.has_debts,
        ),
        interview_score=row.interview_score,
        scored=row.scored,
        flags=tuple(row.flags),
    )


def score_event_row(event: ScoreEvent) -> ScoreEventModel:
    return ScoreEventModel(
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


def to_decision(row: LimitRequestModel, event: ScoreEventModel | None) -> Decision:
    declaration = None
    if event is not None:
        declared = to_score_event(event)
        declaration = Declaration(
            profile=declared.profile,
            flags=tuple(row.declaration_flags),
            declared_at=declared.criado_em,
        )
    return Decision(
        protocol=row.protocol,
        cpf=row.cpf_cliente,
        kind=row.kind,
        outcome=row.status_pedido,
        requested=row.novo_limite_solicitado,
        limit_before=row.limite_atual,
        limit_after=row.limit_after,
        score_before=row.score_before,
        score_after=row.score_after,
        base_score=row.base_score,
        ceiling=row.ceiling,
        policy_version=row.policy_version,
        rule_id=row.rule_id,
        reason_codes=tuple(row.reason_codes),
        origin=row.origin,
        created_at=row.data_hora_solicitacao,
        decided_by=row.decided_by,
        decided_at=row.decided_at,
        analyst_reason=row.analyst_reason,
        customer_reason=row.customer_reason,
        idempotency_key=row.idempotency_key,
        declaration=declaration,
        declaration_id=row.score_event_id,
    )


async def fetch_decisions(
    session: AsyncSession, *where: ColumnElement[bool], limit: int | None = None
) -> list[Decision]:
    """Decisões com a entrevista de cada uma, da mais recente para a mais antiga."""
    stmt = (
        select(LimitRequestModel, ScoreEventModel)
        .outerjoin(ScoreEventModel, ScoreEventModel.id == LimitRequestModel.score_event_id)
        .where(*where)
        .order_by(LimitRequestModel.id.desc())
        .limit(limit)
    )
    return [to_decision(row, event) for row, event in (await session.execute(stmt)).all()]


async def fetch_score_events(
    session: AsyncSession, cpf: str, limit: int | None = None
) -> list[ScoreEvent]:
    stmt = (
        select(ScoreEventModel)
        .where(ScoreEventModel.cpf_cliente == document_key(cpf))
        .order_by(ScoreEventModel.id.desc())
        .limit(limit)
    )
    return [to_score_event(row) for row in (await session.scalars(stmt)).all()]


# ------------------------------------------------------------- repositórios


class ClientRepository:
    async def get_by_cpf(self, cpf: str) -> Client | None:
        async with session_scope() as session:
            row = await session.get(ClientModel, document_key(cpf))
            return to_client(row) if row else None

    async def exists(self, cpf: str) -> bool:
        return await self.get_by_cpf(cpf) is not None

    async def list_demo_personas(self, country: CountryCode = "BR") -> list[Client]:
        """Só os clientes marcados como persona: contas criadas por visitantes ficam de fora."""
        async with session_scope() as session:
            stmt = (
                select(ClientModel)
                .where(ClientModel.is_demo_persona.is_(True), ClientModel.country == country)
                .order_by(ClientModel.score)
            )
            return [to_client(row) for row in (await session.scalars(stmt)).all()]

    async def create(self, client: Client) -> Client:
        """Insere o cliente. Quem decide se o CPF está livre é a chave primária.

        Conferir antes com `exists` não basta: em dois cadastros simultâneos os dois passam
        pela conferência, e o segundo virava um erro 500.
        """
        try:
            async with session_scope() as session:
                row = _client_row(client)
                session.add(row)
                await session.flush()
                created = to_client(row)
        except IntegrityError as exc:
            raise ClientAlreadyExists from exc
        logger.info("Cliente criado: %s (origem=%s)", mask_document(created.cpf), created.origem)
        return created

    async def delete_visitor(self, cpf: str) -> bool:
        """Apaga a conta de um visitante e tudo dela. Um cliente do seed nunca sai por aqui."""
        async with session_scope() as session:
            result = await session.execute(
                delete(ClientModel).where(
                    ClientModel.cpf == document_key(cpf), ClientModel.origem != "seed"
                )
            )
            return rows_changed(result) > 0

    async def list_score_events(self, cpf: str, limit: int | None = 10) -> list[ScoreEvent]:
        async with session_scope() as session:
            return await fetch_score_events(session, cpf, limit)

    async def count_score_events(self, cpf: str) -> int:
        async with session_scope() as session:
            stmt = select(func.count()).where(ScoreEventModel.cpf_cliente == document_key(cpf))
            return int(await session.scalar(stmt) or 0)


class DecisionRepository:
    """Consulta das decisões. Sempre dentro de um cliente: o protocolo sozinho não abre nada."""

    async def list_by_cpf(self, cpf: str, limit: int | None = 50) -> list[Decision]:
        async with session_scope() as session:
            where = LimitRequestModel.cpf_cliente == document_key(cpf)
            return await fetch_decisions(session, where, limit=limit)

    async def list_reviews(self, cpf: str, *, include_decided: bool = False) -> list[Decision]:
        """Os pedidos que passaram por uma pessoa, sem corte por quantidade.

        Filtrar a lista geral depois de lida fazia o pedido em aberto sumir da fila assim que o
        cliente tomasse outras cinquenta decisões.
        """
        reviewed = LimitRequestModel.status_pedido == "pending_review"
        if include_decided:
            reviewed |= LimitRequestModel.decided_by == "analyst"
        async with session_scope() as session:
            owner = LimitRequestModel.cpf_cliente == document_key(cpf)
            return await fetch_decisions(session, owner, reviewed)

    async def count_increases(self, cpf: str) -> int:
        async with session_scope() as session:
            stmt = select(func.count()).where(
                LimitRequestModel.cpf_cliente == document_key(cpf),
                LimitRequestModel.kind == "limit_increase",
            )
            return int(await session.scalar(stmt) or 0)

    async def get(self, cpf: str, protocol: str) -> Decision | None:
        async with session_scope() as session:
            found = await fetch_decisions(
                session,
                LimitRequestModel.cpf_cliente == document_key(cpf),
                LimitRequestModel.protocol == protocol.strip().upper(),
            )
            return found[0] if found else None


class SandboxRepository:
    """Cópias privadas das personas, uma por sessão de visitante."""

    async def replace(self, client: Client, *, key: str, expires_at: datetime) -> Client:
        """Troca a cópia da sessão por uma nova, na mesma transação.

        As decisões e entrevistas da cópia antiga saem junto, por cascata. As entrevistas da persona
        vêm com a nova: sem elas, uma recusa americana não teria motivo nenhum para dizer.
        """
        try:
            async with session_scope() as session:
                await session.execute(delete(ClientModel).where(ClientModel.sandbox_key == key))
                row = _client_row(client)
                row.sandbox_key = key
                row.sandbox_expires_at = expires_at
                session.add(row)
                await session.flush()
                if client.persona_cpf is not None:
                    declared = await fetch_score_events(session, client.persona_cpf)
                    session.add_all(
                        score_event_row(replace(event, cpf_cliente=row.cpf))
                        for event in reversed(declared)
                    )
                return to_client(row)
        except IntegrityError as exc:
            raise ClientAlreadyExists from exc

    async def get(self, key: str) -> Client | None:
        async with session_scope() as session:
            stmt = select(ClientModel).where(ClientModel.sandbox_key == key)
            row = (await session.scalars(stmt)).first()
            return to_client(row) if row else None

    async def touch(self, key: str, expires_at: datetime) -> bool:
        async with session_scope() as session:
            result = await session.execute(
                update(ClientModel)
                .where(ClientModel.sandbox_key == key)
                .values(sandbox_expires_at=expires_at)
            )
            return rows_changed(result) > 0

    async def delete(self, key: str) -> bool:
        async with session_scope() as session:
            result = await session.execute(
                delete(ClientModel).where(ClientModel.sandbox_key == key)
            )
            return rows_changed(result) > 0

    async def purge(self, *, keep_newest: int) -> int:
        """Apaga as vencidas e, se ainda sobrarem demais, as que estão há mais tempo paradas."""
        async with session_scope() as session:
            expired = await session.execute(
                delete(ClientModel).where(
                    ClientModel.origem == SANDBOX_ORIGIN,
                    ClientModel.sandbox_expires_at <= clock.now_utc(),
                )
            )
            idle: Sequence[str] = (
                await session.scalars(
                    select(ClientModel.cpf)
                    .where(ClientModel.origem == SANDBOX_ORIGIN)
                    .order_by(ClientModel.sandbox_expires_at.desc(), ClientModel.cpf)
                    .offset(keep_newest)
                )
            ).all()
            if idle:
                await session.execute(delete(ClientModel).where(ClientModel.cpf.in_(idle)))
            return rows_changed(expired) + len(idle)

    async def count(self) -> int:
        async with session_scope() as session:
            stmt = select(func.count()).where(ClientModel.origem == SANDBOX_ORIGIN)
            return int(await session.scalar(stmt) or 0)
