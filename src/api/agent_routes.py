"""O cliente cria, vê e revoga o acesso do assistente dele. O assistente entra por `/mcp`."""

from fastapi import APIRouter, Depends, HTTPException, Response, status

from src.api.conversation_routes import CurrentCustomer, CurrentSession
from src.api.services import agent_access_service
from src.config import get_settings
from src.conversation.session import Session
from src.country import country_of
from src.models.agent_schemas import (
    AgentAccessCreated,
    AgentAccessRequest,
    AgentAccessView,
    AgentCallView,
)
from src.services.agent_access_service import AccessStatus


def require_mcp_enabled() -> None:
    """404 e não 403: desligado, não há o que criar nem revogar."""
    if not get_settings().mcp_enabled:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")


router = APIRouter(prefix="/agent-access")
_ONLY_WHEN_ON = [Depends(require_mcp_enabled)]


async def _fields(session: Session, cpf: str, found: AccessStatus | None) -> dict:
    fields = {
        "url": get_settings().mcp_url(),
        "country": session.country,
        "currency": country_of(session.country).currency,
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


@router.post("", response_model=AgentAccessCreated, dependencies=_ONLY_WHEN_ON)
async def create_agent_access(
    payload: AgentAccessRequest, session: CurrentSession, cpf: CurrentCustomer
) -> AgentAccessCreated:
    """Um acesso por conversa: criar outro revoga o anterior."""
    token, created = await agent_access_service.grant(session, cpf, payload.max_amount)
    return AgentAccessCreated(token=token, **await _fields(session, cpf, created))


@router.get(
    "",
    response_model=AgentAccessView,
    responses={204: {"description": "The MCP server is switched off, so there is nothing to offer"}},
)
async def read_agent_access(
    session: CurrentSession, cpf: CurrentCustomer
) -> AgentAccessView | Response:
    """A tela pergunta isto em toda conversa. Um 404 apareceria como erro no console do navegador."""
    if not get_settings().mcp_enabled:
        return Response(status_code=status.HTTP_204_NO_CONTENT)
    return AgentAccessView(**await _fields(session, cpf, await agent_access_service.status(session)))


@router.delete("", status_code=status.HTTP_204_NO_CONTENT, dependencies=_ONLY_WHEN_ON)
async def revoke_agent_access(session: CurrentSession, _cpf: CurrentCustomer) -> None:
    await agent_access_service.revoke(session)
