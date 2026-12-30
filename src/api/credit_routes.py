"""Limite, aumento e entrevista."""

from fastapi import APIRouter

from src.api.dependencies import TokenCpf
from src.api.services import credit_agent, interview_agent
from src.models.schemas import (
    CreditLimitResponse,
    InterviewResponse,
    InterviewSubmission,
    LimitIncreaseRequest,
    LimitIncreaseResponse,
)

router = APIRouter()


@router.get("/credit/limit", response_model=CreditLimitResponse)
async def get_credit_limit(cpf: TokenCpf) -> CreditLimitResponse:
    return await credit_agent.get_limit(cpf)


@router.post("/credit/request_increase", response_model=LimitIncreaseResponse)
async def request_limit_increase(
    payload: LimitIncreaseRequest, cpf: TokenCpf
) -> LimitIncreaseResponse:
    """Diz o que o pedido daria. Com `confirm: true`, decide e grava."""
    return await credit_agent.request_increase(cpf, payload, origin="api")


@router.post("/interview/submit", response_model=InterviewResponse)
async def submit_interview(payload: InterviewSubmission, cpf: TokenCpf) -> InterviewResponse:
    """Diz o que as respostas fariam com o score. Com `confirm: true`, recalcula e grava."""
    return await interview_agent.submit(cpf, payload, origin="api")
