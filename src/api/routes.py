"""As rotas da API: os routers por assunto e, por enquanto, as do chat."""

from fastapi import APIRouter, Depends, HTTPException, Request, status

from src.api import (
    account_routes,
    credit_routes,
    decision_routes,
    demo_routes,
    exchange_routes,
    me_routes,
    review_routes,
)
from src.api.dependencies import require_demo_mode
from src.api.services import (
    address_service,
    client_repository,
    cpf_provider,
    credit_agent,
    demo_service,
    exchange_agent,
    llm_service,
    orchestrator,
    signup_service,
    triage_agent,
)
from src.i18n import t
from src.models.schemas import (
    DemoLoginRequest,
    SessionSnapshotResponse,
    UnifiedChatRequest,
    UnifiedChatResponse,
)
from src.services.rate_limit import limit
from src.utils.formatting import format_brl

# `src/main.py` e os testes buscam os serviços por aqui.
__all__ = [
    "address_service",
    "client_repository",
    "cpf_provider",
    "credit_agent",
    "exchange_agent",
    "llm_service",
    "orchestrator",
    "router",
    "signup_service",
    "triage_agent",
]

router = APIRouter()
router.include_router(account_routes.router)
router.include_router(credit_routes.router)
router.include_router(decision_routes.router)
router.include_router(review_routes.router)
router.include_router(me_routes.router)
router.include_router(exchange_routes.router)
router.include_router(demo_routes.router)


# ------------------------------------------------------------------ chat unificado


@router.post("/unified/init", response_model=UnifiedChatResponse)
async def init_unified_chat() -> UnifiedChatResponse:
    return await orchestrator.init_session()


@router.post("/unified/chat", response_model=UnifiedChatResponse)
@limit("chat")
async def unified_chat(request: Request, payload: UnifiedChatRequest) -> UnifiedChatResponse:
    return await orchestrator.process_message(payload)


@router.get("/unified/session/{session_id}", response_model=SessionSnapshotResponse)
async def get_session(session_id: str) -> SessionSnapshotResponse:
    """Permite ao front retomar a conversa depois de um F5, em vez de recomeçar."""
    snapshot = orchestrator.get_snapshot(session_id)
    if snapshot is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=t("api.session_not_found")
        )
    return SessionSnapshotResponse(**snapshot)


@router.post(
    "/unified/demo-login",
    response_model=UnifiedChatResponse,
    dependencies=[Depends(require_demo_mode)],
)
async def demo_login(payload: DemoLoginRequest) -> UnifiedChatResponse:
    """Entra como uma persona em uma chamada só.

    O front poderia mandar CPF e data como duas mensagens de chat, mas isso exibiria o
    CPF como se o visitante o tivesse digitado e deixaria a sessão autenticada pela
    metade se a segunda chamada falhasse.
    """
    client = await demo_service.get_persona(payload.persona_id)
    if client is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=t("api.persona_not_found")
        )

    greeting = t(
        "demo.greeting",
        name=client.nome,
        score=client.score,
        limit=format_brl(client.limite_atual),
    )
    return await orchestrator.login_as_client(
        payload.session_id, client, greeting=greeting
    )
