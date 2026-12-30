"""O cliente cria, vê e revoga o acesso do assistente dele. O assistente entra por `/mcp`."""

from fastapi import APIRouter, Depends, HTTPException, status

from src.api.conversation_routes import CurrentCustomer, CurrentSession
from src.api.services import agent_access_service
from src.config import get_settings
from src.models.agent_schemas import (
    AgentAccessCreated,
    AgentAccessRequest,
    AgentAccessView,
    AgentCallView,
)
from src.services.agent_access_service import AccessStatus


def require_mcp_enabled() -> None:
    """404 e não 403: desligado, o recurso não existe, e a tela não o oferece."""
    if not get_settings().mcp_enabled:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")


router = APIRouter(prefix="/agent-access", dependencies=[Depends(require_mcp_enabled)])


async def _fields(cpf: str, found: AccessStatus | None) -> dict:
    fields = {
        "url": get_settings().mcp_url(),
        "suggested_max": await agent_access_service.suggested_maximum(cpf),
    }
    if found is None:
        return fields
    return {
        **fields,
        "max_amount": found.access.max_amount,
        "expires_at": found.expires_at,
        "calls": [AgentCallView.model_validate(c, from_attributes=True) for c in found.calls],
    }


@router.post("", response_model=AgentAccessCreated)
async def create_agent_access(
    payload: AgentAccessRequest, session: CurrentSession, cpf: CurrentCustomer
) -> AgentAccessCreated:
    """Um acesso por conversa: criar outro revoga o anterior."""
    token, created = await agent_access_service.grant(session, cpf, payload.max_amount)
    return AgentAccessCreated(token=token, **await _fields(cpf, created))


@router.get("", response_model=AgentAccessView)
async def read_agent_access(session: CurrentSession, cpf: CurrentCustomer) -> AgentAccessView:
    return AgentAccessView(**await _fields(cpf, await agent_access_service.status(session)))


@router.delete("", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_agent_access(session: CurrentSession, _cpf: CurrentCustomer) -> None:
    await agent_access_service.revoke(session)
