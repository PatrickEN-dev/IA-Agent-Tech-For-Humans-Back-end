"""Casos de atendimento: falar com uma pessoa e relatar roubo ou fraude.

"Vou te transferir" sem ninguém do outro lado é uma promessa vazia. Aqui o pedido vira um registro
com protocolo, que pode ser consultado depois, e o texto diz com clareza que esta é uma
demonstração.
"""

import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from src.db.models import SupportCaseModel
from src.db.session import session_scope
from src.services.decision_service import new_protocol
from src.utils import clock
from src.utils.cpf import mask_cpf, strip_cpf

logger = logging.getLogger(__name__)

CaseKind = Literal["handoff", "security"]

# Diferente do "BA" das decisões: pelo protocolo já se sabe em qual lista procurar.
PROTOCOL_PREFIX = "AT"


@dataclass(frozen=True)
class SupportCase:
    protocol: str
    kind: CaseKind
    created_at: datetime
    related_protocol: str | None = None
    closed_at: datetime | None = None

    @property
    def is_open(self) -> bool:
        return self.closed_at is None


@dataclass(frozen=True)
class OpenedCase:
    case: SupportCase
    # Falso quando o cliente já tinha um caso deste tipo, e é ele que volta.
    created: bool


class SupportService:
    async def open_case(
        self, cpf: str, kind: CaseKind, *, related_protocol: str | None = None
    ) -> OpenedCase:
        """Registra o caso, ou devolve o que já está aberto. Um por tipo, garantido pelo banco."""
        case = SupportCase(
            new_protocol(prefix=PROTOCOL_PREFIX), kind, clock.now_utc(), related_protocol
        )
        try:
            async with session_scope() as session:
                session.add(
                    SupportCaseModel(
                        protocol=case.protocol,
                        cpf_cliente=strip_cpf(cpf),
                        kind=kind,
                        related_protocol=related_protocol,
                        created_at=case.created_at,
                    )
                )
        except IntegrityError:
            known = next(
                (each for each in await self.list_cases(cpf) if each.kind == kind and each.is_open),
                None,
            )
            if known is None:
                raise
            return OpenedCase(known, created=False)
        logger.info("Caso %s (%s) aberto para %s", case.protocol, kind, mask_cpf(cpf))
        return OpenedCase(case, created=True)

    async def close_case(self, cpf: str, protocol: str) -> None:
        """O cliente não precisa mais. Encerrar de novo não muda nada, nem a hora do primeiro."""
        async with session_scope() as session:
            await session.execute(
                update(SupportCaseModel)
                .where(
                    SupportCaseModel.cpf_cliente == strip_cpf(cpf),
                    SupportCaseModel.protocol == protocol,
                    SupportCaseModel.closed_at.is_(None),
                )
                .values(closed_at=clock.now_utc())
            )
        logger.info("Caso %s encerrado por %s", protocol, mask_cpf(cpf))

    async def list_cases(self, cpf: str) -> list[SupportCase]:
        """Os casos deste cliente, abertos e encerrados, do mais novo para o mais antigo."""
        async with session_scope() as session:
            rows = await session.scalars(
                select(SupportCaseModel)
                .where(SupportCaseModel.cpf_cliente == strip_cpf(cpf))
                .order_by(SupportCaseModel.id.desc())
            )
            return [
                SupportCase(
                    row.protocol, row.kind, row.created_at, row.related_protocol, row.closed_at
                )
                for row in rows
            ]
