"""Os quatro clientes americanos da demonstração, um para cada resultado.

As respostas da entrevista vêm junto do score porque um explica o outro: a política americana chega a
estes scores com estas respostas. Os IDs só existem neste banco.
"""

from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal

from src.country import policy_for
from src.db.repositories import ClientRepository
from src.db.unit_of_work import CreditUnit, run_credit_unit
from src.models.domain import Client, ScoreEvent
from src.policy.credit_policy import FinancialProfile
from src.utils import clock

# Mais que os 30 dias de intervalo: uma entrevista nova já pode contar.
INTERVIEW_AGE = timedelta(days=45)


@dataclass(frozen=True)
class UsCustomer:
    client: Client
    profile: FinancialProfile
    ceiling: Decimal


def _customer(
    document: str,
    name: str,
    born: str,
    *,
    score: int,
    base: int,
    limit: int,
    ceiling: int,
    income: int,
    expenses: int,
    work: str,
    past_due: bool = False,
) -> UsCustomer:
    return UsCustomer(
        client=Client(
            cpf=document,
            nome=name,
            data_nascimento=born,
            score=score,
            base_score=base,
            limite_atual=Decimal(limit),
            is_demo_persona=True,
            country="US",
        ),
        profile=FinancialProfile(Decimal(income), work, Decimal(expenses), None, past_due),
        ceiling=Decimal(ceiling),
    )


# Um não.
DENISE = _customer(
    "AG31607427", "Denise Walker", "1991-06-23", score=316, base=314, limit=300, ceiling=500,
    income=2350, expenses=2150, work="SELF_EMPLOYED", past_due=True,
)  # fmt: skip
# Um sim.
LUIS = _customer(
    "AG50511773", "Luis Ortega", "1986-10-17", score=552, base=376, limit=1500, ceiling=3000,
    income=4100, expenses=2600, work="PART_TIME",
)  # fmt: skip
# Vai para uma pessoa.
GRACE = _customer(
    "AG72084312", "Grace Okafor", "1983-03-28", score=722, base=630, limit=6000, ceiling=10000,
    income=7400, expenses=4100, work="FULL_TIME",
)  # fmt: skip
# Já está no máximo.
HELEN = _customer(
    "AG92035864", "Helen Kowalski", "1957-11-15", score=920, base=866, limit=25000, ceiling=25000,
    income=6200, expenses=2300, work="RETIRED",
)  # fmt: skip

US_CUSTOMERS = (DENISE, LUIS, GRACE, HELEN)


async def open_account(customer: UsCustomer) -> Client:
    """Grava o cliente e a entrevista dele no banco do teste."""
    client = await ClientRepository().create(customer.client)
    base = customer.client.base_score
    assert base is not None
    interview = ScoreEvent(
        cpf_cliente=client.cpf,
        score_anterior=base,
        score_novo=client.score,
        origem="entrevista",
        criado_em=clock.now_utc() - INTERVIEW_AGE,
        profile=customer.profile,
        interview_score=policy_for("US").interview_points(customer.profile).total,
        scored=True,
    )

    async def add(unit: CreditUnit) -> None:
        await unit.add_score_event(interview)

    await run_credit_unit(add)
    return client
