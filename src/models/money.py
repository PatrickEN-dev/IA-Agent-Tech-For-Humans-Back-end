"""Dinheiro é `Decimal` com duas casas, do JSON de entrada ao banco.

Com `float`, um pedido de 14999.999999 era aprovado e gravado assim, e `Infinity` entrava na
trilha de auditoria antes de derrubar a resposta. Aqui existe uma definição só do que é um
valor válido, usada pelos schemas e pela coluna do banco: finito, em centavos inteiros e
dentro de um teto.
"""

from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Annotated

from pydantic import Field, PlainSerializer, WithJsonSchema

CENT = Decimal("0.01")
# Mesmo teto que o chat já usa: acima disso é erro de digitação, não um pedido.
MAX_MONEY = Decimal("1000000.00")

# No JSON sai número, que é o que o contrato da API promete; o Pydantic mandaria string.
_JsonNumber = PlainSerializer(float, return_type=float, when_used="json")

Money = Annotated[
    Decimal,
    Field(gt=0, le=MAX_MONEY, decimal_places=2, allow_inf_nan=False),
    _JsonNumber,
]
# Renda, despesa e limite podem ser zero. Um pedido de limite, não.
MoneyOrZero = Annotated[
    Decimal,
    Field(ge=0, le=MAX_MONEY, decimal_places=2, allow_inf_nan=False),
    _JsonNumber,
]
# Valor que o próprio sistema calculou: já nasce em centavos, e uma conversão de moeda pode
# passar do teto que vale para o que o cliente digita. O esquema diz "número", que é o que sai no
# JSON; o padrão do Pydantic para `Decimal` diz "número ou texto".
MoneyOut = Annotated[Decimal, _JsonNumber, WithJsonSchema({"type": "number"})]


def as_money(value: Decimal | int | float | str) -> Decimal:
    """Normaliza para duas casas e recusa o que não cabe em centavos.

    Não arredonda: arredondar em silêncio é decidir um valor que ninguém pediu. Quem calcula
    um valor (uma fração do teto, uma conversão) usa `round_money` e assume a escolha.
    """
    try:
        amount = Decimal(str(value))
        if not amount.is_finite():
            raise ValueError(f"valor monetario nao finito: {value!r}")
        # Um valor absurdo (1e30) não cabe na precisão e estoura aqui, não na conversão acima.
        cents = amount.quantize(CENT)
    except InvalidOperation as exc:
        raise ValueError(f"valor monetario invalido: {value!r}") from exc
    if cents != amount:
        raise ValueError(f"valor monetario com fracao de centavo: {value!r}")
    return cents


def round_money(value: Decimal | int | float | str) -> Decimal:
    """Arredonda um valor calculado para centavos, meio centavo para cima."""
    return Decimal(str(value)).quantize(CENT, rounding=ROUND_HALF_UP)


def to_cents(value: Decimal | int | float | str) -> int:
    return int(as_money(value) * 100)


def from_cents(cents: int) -> Decimal:
    return (Decimal(cents) / 100).quantize(CENT)
