"""Tokens do assistente do cliente e o registro das chamadas dele."""

from datetime import datetime, timedelta
from decimal import Decimal

from sqlalchemy import ColumnElement, Update, delete, select, update
from sqlalchemy.exc import IntegrityError

from src.db.models import AgentCallModel, AgentTokenModel
from src.db.session import session_scope
from src.models.domain import AgentAccess, AgentCall, AgentCallOutcome
from src.utils import clock

# Quanto tempo o registro das chamadas sobrevive ao acesso.
_KEPT_AFTER_EXPIRY = timedelta(days=1)


def _to_access(row: AgentTokenModel) -> AgentAccess:
    return AgentAccess(
        id=row.id,
        token_hash=row.token_hash,
        cpf=row.cpf_cliente,
        session_key=row.session_key,
        max_amount=row.max_amount,
        expires_at=row.expires_at,
    )


class AgentAccessRepository:
    async def replace(
        self,
        *,
        token_hash: str,
        cpf: str,
        session_key: str,
        max_amount: Decimal,
        expires_at: datetime,
    ) -> AgentAccess:
        """Grava o acesso novo e revoga, na mesma transação, o que esta conversa já tivesse."""
        now = clock.now_utc()
        async with session_scope() as session:
            await session.execute(
                delete(AgentTokenModel).where(
                    AgentTokenModel.cpf_cliente == cpf,
                    AgentTokenModel.expires_at < now - _KEPT_AFTER_EXPIRY,
                )
            )
            await session.execute(_revocation(session_key, now))
            row = AgentTokenModel(
                token_hash=token_hash,
                cpf_cliente=cpf,
                session_key=session_key,
                max_amount=max_amount,
                expires_at=expires_at,
            )
            session.add(row)
            await session.flush()
            return _to_access(row)

    async def by_token(self, token_hash: str) -> AgentAccess | None:
        return await self._active(AgentTokenModel.token_hash == token_hash)

    async def by_session(self, session_key: str) -> AgentAccess | None:
        return await self._active(AgentTokenModel.session_key == session_key)

    async def _active(self, condition: ColumnElement[bool]) -> AgentAccess | None:
        async with session_scope() as session:
            row = await session.scalar(
                select(AgentTokenModel).where(
                    condition,
                    AgentTokenModel.revoked_at.is_(None),
                    AgentTokenModel.expires_at > clock.now_utc(),
                )
            )
            return _to_access(row) if row else None

    async def revoke(self, session_key: str) -> None:
        async with session_scope() as session:
            await session.execute(_revocation(session_key, clock.now_utc()))

    async def add_call(self, access: AgentAccess, tool: str, outcome: AgentCallOutcome) -> None:
        try:
            async with session_scope() as session:
                session.add(AgentCallModel(token_id=access.id, tool=tool, outcome=outcome))
        except IntegrityError:
            # O cliente saiu no meio da chamada e a cópia da persona levou o acesso junto: não há
            # mais para quem registrar.
            return

    async def list_calls(self, access: AgentAccess, limit: int) -> list[AgentCall]:
        """As últimas chamadas, da mais nova para a mais velha."""
        async with session_scope() as session:
            rows = await session.scalars(
                select(AgentCallModel)
                .where(AgentCallModel.token_id == access.id)
                .order_by(AgentCallModel.id.desc())
                .limit(limit)
            )
            return [AgentCall(row.tool, row.created_at, row.outcome) for row in rows]  # type: ignore[arg-type]


def _revocation(session_key: str, now: datetime) -> Update:
    return (
        update(AgentTokenModel)
        .where(AgentTokenModel.session_key == session_key, AgentTokenModel.revoked_at.is_(None))
        .values(revoked_at=now)
    )
