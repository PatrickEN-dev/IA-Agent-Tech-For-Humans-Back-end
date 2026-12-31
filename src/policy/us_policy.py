"""A política dos Estados Unidos: a mesma conta da brasileira, com outra tabela.

Os valores são em dólares e nunca saem de uma conversão. O que muda além do teto:

- a renda pesa mais: ninguém pergunta por dependentes, e sem esses pontos o dobro da despesa valeria
  pouco. Com o peso daqui, dá 400 dos 500 pontos;
- meio período, aposentadoria e outra renda valem o mesmo que tempo integral. A lei americana não
  deixa descontar uma renda por ela vir daí, e por isso o zero é de quem está sem renda, nunca de
  quem não trabalha;
- dependentes têm máximo zero, porque a pergunta não é feita.
"""

from dataclasses import replace
from decimal import Decimal
from types import MappingProxyType

from src.policy.credit_policy import CREDIT_POLICY, ScoreBand

US_CREDIT_POLICY = replace(
    CREDIT_POLICY,
    version="US-2027.1",
    bands=(
        ScoreBand(0, 299, Decimal("300.00")),
        ScoreBand(300, 399, Decimal("500.00")),
        ScoreBand(400, 499, Decimal("1500.00")),
        ScoreBand(500, 599, Decimal("3000.00")),
        ScoreBand(600, 699, Decimal("5000.00")),
        ScoreBand(700, 799, Decimal("10000.00")),
        ScoreBand(800, 899, Decimal("15000.00")),
        ScoreBand(900, 1000, Decimal("25000.00")),
    ),
    income_weight=200,
    income_points_max=500,
    employment_points=MappingProxyType(
        {
            "FULL_TIME": 300,
            "PART_TIME": 300,
            "RETIRED": 300,
            "OTHER_INCOME": 300,
            "SELF_EMPLOYED": 200,
            "NO_INCOME": 0,
        }
    ),
    dependents_points=(0,),
    debt_free_points=200,
    in_debt_points=-100,
    max_plausible_income=Decimal("40000"),
)
