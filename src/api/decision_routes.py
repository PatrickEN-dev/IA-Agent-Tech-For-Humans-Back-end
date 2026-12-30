"""As decisões de crédito do visitante: ler, simular a próxima e pedir que uma pessoa reveja.

O CPF vem sempre da sessão. Nenhuma rota aceita um CPF no pedido, então não há um parâmetro para
trocar e ver a conta do vizinho.
"""

from fastapi import APIRouter, Depends, Request

from src.api.conversation_routes import CurrentCustomer
from src.api.dependencies import answer_in_language_of, never_cache, require_demo_mode
from src.api.services import decision_service, review_service
from src.models.credit_schemas import (
    DecisionList,
    DecisionView,
    ReviewRequest,
    SimulateRequest,
    SimulationView,
)
from src.policy.credit_policy import FinancialProfile
from src.services.rate_limit import limit

router = APIRouter(dependencies=[Depends(never_cache)])


@router.get("/decisions", response_model=DecisionList)
async def list_decisions(cpf: CurrentCustomer) -> DecisionList:
    decisions = await decision_service.list_decisions(cpf)
    return DecisionList(items=[DecisionView.of(decision) for decision in decisions])


@router.get("/decisions/{protocol}", response_model=DecisionView)
async def get_decision(protocol: str, cpf: CurrentCustomer) -> DecisionView:
    return DecisionView.of(await decision_service.get_decision(cpf, protocol))


@router.post(
    "/decisions/{protocol}/review",
    response_model=DecisionView,
    # Fora da demonstração não há quem analise, e aceitar o pedido seria prometer uma resposta.
    dependencies=[Depends(require_demo_mode)],
)
async def request_review(
    protocol: str, cpf: CurrentCustomer, payload: ReviewRequest | None = None
) -> DecisionView:
    """O cliente contesta uma recusa automática."""
    answer_in_language_of(payload)
    reason = payload.reason if payload else None
    return DecisionView.of(await review_service.request_review(cpf, protocol, reason))


@router.post("/credit/simulate", response_model=SimulationView)
@limit("simulate")
async def simulate(
    request: Request, payload: SimulateRequest, cpf: CurrentCustomer
) -> SimulationView:
    """E se? A mesma política da decisão de verdade, sem gravar nada."""
    answer_in_language_of(payload)
    profile = FinancialProfile(**payload.profile.model_dump()) if payload.profile else None
    return SimulationView.of(
        await decision_service.simulate(cpf, payload.requested_limit, profile)
    )
