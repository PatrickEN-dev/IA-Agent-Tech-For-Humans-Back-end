"""Tipos de coluna que dão o mesmo resultado em SQLite e em Postgres."""

from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import BigInteger, DateTime
from sqlalchemy.engine import Dialect
from sqlalchemy.types import TypeDecorator

from src.models.money import from_cents, to_cents


class Money(TypeDecorator[Decimal]):
    """Valor em reais, guardado como centavos inteiros.

    `NUMERIC` resolveria no Postgres, mas o SQLite o guarda como ponto flutuante e a
    comparação `limite_atual = :esperado` da escrita condicional deixaria de ser exata.
    """

    impl = BigInteger
    cache_ok = True

    def process_bind_param(self, value: Decimal | None, dialect: Dialect) -> int | None:
        return None if value is None else to_cents(value)

    def process_result_value(self, value: int | None, dialect: Dialect) -> Decimal | None:
        return None if value is None else from_cents(value)


class UtcDateTime(TypeDecorator[datetime]):
    """Instante sempre em UTC e sempre com fuso.

    O SQLite devolve a data sem fuso e o Postgres com: sem este tipo, a mesma trilha de
    auditoria tinha dois significados, dependendo do banco.
    """

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("instante sem fuso horario: use clock.now_utc()")
        return value.astimezone(UTC)

    def process_result_value(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
