"""As sondas. "O processo está de pé" e "dá para atender alguém" são perguntas diferentes.

`/health/live` não olha nada fora do processo: é a sonda do container, e reiniciar não conserta
um banco fora do ar. `/health/ready` confere o que o atendimento precisa e é a do Render, que só
manda visitante para uma versão nova depois que ela responde. O modelo aparece ali como
informação e não como condição, porque sem ele o assistente atende com regras.

`/health` continua em `src/main.py` com o formato de sempre, para quem já o lia.
"""

import asyncio
import logging
from typing import Any, Literal

from fastapi import APIRouter, Request, Response, status
from pydantic import BaseModel
from sqlalchemy import func, select

from src.api.routes import llm_service
from src.config import get_settings
from src.db.models import ClientModel, ScoreLimitModel
from src.db.session import session_scope

DATABASE_TIMEOUT_SECONDS = 2.0

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/health")


class LiveResponse(BaseModel):
    status: Literal["alive"] = "alive"


class ReadyResponse(BaseModel):
    status: Literal["ready", "not_ready"]
    # `empty` é um banco que responde mas não foi semeado: ninguém entraria nele.
    database: Literal["ok", "empty", "unavailable"]
    # "full" ou "rules_only"; `reason` diz por quê.
    mode: str
    reason: str | None
    model: str | None
    breaker: str
    # De onde sai a chave do limite por visitante. "connection" em produção quer dizer que
    # falta PROXY_SECRET e que todos os visitantes dividem a mesma cota.
    visitor_address: Literal["proxy", "connection"]
    version: str
    commit: str | None


@router.get("/live")
async def live() -> LiveResponse:
    return LiveResponse()


async def _database_state() -> Literal["ok", "empty", "unavailable"]:
    async def count_seed() -> tuple[int, int]:
        async with session_scope() as session:
            clients = await session.scalar(select(func.count()).select_from(ClientModel))
            bands = await session.scalar(select(func.count()).select_from(ScoreLimitModel))
            return clients or 0, bands or 0

    try:
        counts = await asyncio.wait_for(count_seed(), DATABASE_TIMEOUT_SECONDS)
    except Exception as error:
        # Qualquer falha do banco tem a mesma resposta aqui; o tipo no log diz qual foi.
        logger.warning("Readiness: database check failed (%s)", type(error).__name__)
        return "unavailable"
    return "ok" if all(counts) else "empty"


@router.get("/ready", responses={503: {"model": ReadyResponse}})
async def ready(request: Request, response: Response) -> ReadyResponse:
    settings = get_settings()
    database = await _database_state()
    model: dict[str, Any] = llm_service.gateway.status()
    if database != "ok":
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return ReadyResponse(
        status="ready" if database == "ok" else "not_ready",
        database=database,
        mode=model["mode"],
        reason=model["reason"],
        model=model["model"],
        breaker=model["breaker"],
        visitor_address="proxy" if settings.proxy_secret else "connection",
        version=request.app.version,
        commit=settings.render_git_commit,
    )
