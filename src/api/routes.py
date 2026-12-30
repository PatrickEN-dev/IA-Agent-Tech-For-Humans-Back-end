"""As rotas da API, um router por assunto."""

from fastapi import APIRouter

from src.api import (
    account_routes,
    agent_routes,
    conversation_routes,
    credit_routes,
    decision_routes,
    demo_routes,
    exchange_routes,
    me_routes,
    review_routes,
)
from src.api.services import (
    address_service,
    client_repository,
    cpf_provider,
    credit_agent,
    exchange_agent,
    llm_service,
    signup_service,
    triage_agent,
)

# `src/main.py` e os testes buscam os serviços por aqui.
__all__ = [
    "address_service",
    "client_repository",
    "cpf_provider",
    "credit_agent",
    "exchange_agent",
    "llm_service",
    "router",
    "signup_service",
    "triage_agent",
]

router = APIRouter()
router.include_router(account_routes.router)
router.include_router(conversation_routes.router)
router.include_router(credit_routes.router)
router.include_router(decision_routes.router)
router.include_router(review_routes.router)
router.include_router(me_routes.router)
router.include_router(exchange_routes.router)
router.include_router(demo_routes.router)
router.include_router(agent_routes.router)
