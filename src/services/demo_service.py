"""Personas de demonstração: entrar no produto sem conhecer nenhum CPF.

As personas não são uma lista fixa no código. Elas saem do banco (coluna
`is_demo_persona`, definida no seed por faixa de score) e a descrição de cada uma é
montada a partir do score e da tabela de limites. Trocar o seed troca as personas, sem
editar código nem arriscar uma lista que diverge dos dados.
"""

import logging
from decimal import Decimal

from src.config import get_settings
from src.country import CountryCode, country_of, policy_for
from src.country.document import format_document
from src.db.repositories import ClientRepository
from src.i18n import t
from src.models.domain import Client
from src.models.schemas import DemoPersona, GoalCode
from src.policy.credit_policy import evaluate_increase
from src.utils.formatting import format_money

logger = logging.getLogger(__name__)


def _goal_code(client: Client, ceiling: Decimal) -> GoalCode:
    """O que este cliente veio mostrar, perguntado à política e não anotado à mão no seed."""
    if client.limite_atual >= ceiling:
        return "at_ceiling"
    country = country_of(client.country)
    if client.score >= country.policy.review_min_score:
        return "review"
    # Um valor simbólico quase sempre cabe no teto, e não mostraria diferença nenhuma.
    asked = client.limite_atual + country.typical_raise
    outcome = evaluate_increase(
        client.score, client.limite_atual, asked, policy=country.policy
    ).outcome
    return "approved" if outcome == "approved" else "denied"


def _profile_line(client: Client, ceiling: Decimal) -> str:
    """Uma linha dizendo o que esse perfil demonstra na prática.

    Sai do limite comparado com o teto, não do score sozinho: a persona de score mais alto já
    está no teto, e prometer que "quase tudo é aprovado na hora" era falso justamente para ela.
    """
    room = "room" if client.limite_atual < ceiling else "full"
    policy = policy_for(client.country)
    reviewed = client.score >= policy.review_min_score
    return t(
        "demo.profile",
        score=client.score,
        limit=format_money(client.limite_atual),
        ceiling=format_money(ceiling),
        outcome=t(
            f"demo.outcome_{room}_{'review' if reviewed else 'denial'}",
            ceiling=format_money(ceiling),
            review_limit=format_money(ceiling * policy.review_multiplier),
        ),
    )


class DemoService:
    def __init__(
        self,
        client_repository: ClientRepository | None = None,
    ) -> None:
        self._settings = get_settings()
        self._clients = client_repository or ClientRepository()

    async def list_personas(self, country_code: CountryCode = "BR") -> list[DemoPersona]:
        clients = await self._clients.list_demo_personas(country_code)
        personas: list[DemoPersona] = []

        for client in clients:
            country = country_of(client.country)
            ceiling = country.policy.ceiling_for(client.score)
            personas.append(
                DemoPersona(
                    # O CPF é o id: são dados fictícios e públicos na própria listagem,
                    # e isso evita um mapa de ids paralelo que pode sair do ar com o seed.
                    id=client.cpf,
                    nome=client.nome,
                    primeiro_nome=client.first_name,
                    country=country.code,
                    currency=country.currency,
                    document=client.cpf,
                    document_formatted=format_document(client.cpf),
                    cpf=client.cpf,
                    cpf_formatado=format_document(client.cpf),
                    data_nascimento=client.data_nascimento,
                    score=client.score,
                    limite_atual=client.limite_atual,
                    max_limit_for_score=ceiling,
                    perfil=_profile_line(client, ceiling),
                    goal_code=_goal_code(client, ceiling),
                )
            )

        return personas

    async def get_persona(self, persona_id: str) -> Client | None:
        client = await self._clients.get_by_cpf(persona_id)
        if client is None or not client.is_demo_persona:
            return None
        return client
