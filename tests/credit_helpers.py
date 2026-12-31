"""Clientes e relógio para os testes que gravam no banco."""

from datetime import datetime
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from src.db.models import LimitRequestModel
from src.db.repositories import ClientRepository
from src.db.session import session_scope
from src.models.domain import Client
from src.policy.credit_policy import FinancialProfile
from src.utils import clock
from src.utils.cpf import random_valid_cpf

clients = ClientRepository()


async def make_client(score: int = 720, limit: str = "8000", **fields: object) -> Client:
    """Por padrão, a Fernanda dos achados: score 720, limite 8.000 e teto 15.000."""
    return await clients.create(
        Client(
            cpf=random_valid_cpf(),
            nome="Fernanda Teste",
            data_nascimento="1988-04-18",
            score=score,
            limite_atual=Decimal(limit),
            origem="signup",
            **fields,  # type: ignore[arg-type]
        )
    )


async def reload(client: Client) -> Client:
    current = await clients.get_by_cpf(client.cpf)
    assert current is not None
    return current


async def count_decisions(cpf: str) -> int:
    async with session_scope() as session:
        stmt = select(func.count()).where(LimitRequestModel.cpf_cliente == cpf)
        return int(await session.scalar(stmt) or 0)


def travel_to(monkeypatch: pytest.MonkeyPatch, moment: datetime) -> None:
    monkeypatch.setattr(clock, "now_utc", lambda: moment)


def answers(
    renda: str = "8000",
    emprego: str = "CLT",
    despesas: str = "3000",
    dependentes: int | None = 0,
    dividas: bool = False,
) -> FinancialProfile:
    return FinancialProfile(Decimal(renda), emprego, Decimal(despesas), dependentes, dividas)
