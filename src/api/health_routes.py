"""Duas perguntas diferentes: o processo responde, e ele consegue atender?

`live` não toca em nada de fora: se consultasse o banco, uma queda dele faria a plataforma
reiniciar um processo saudável. `ready` consulta, porque sem banco nenhuma conversa funciona. O
modelo fora do ar não conta como defeito: o assistente segue só com regras, e a resposta diz isso.
"""

import asyncio
import logging
from typing import Literal

from fastapi import APIRouter, Request, Response, status
from pydantic import BaseModel

from src.api.services import client_repository, llm_service
from src.config import get_settings
from src.db.repositories import ScoreLimitRepository

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/health")

DatabaseState = Literal["ok", "empty", "unavailable"]

# Abaixo do prazo da plataforma: um banco pendurado precisa virar "não", e não silêncio.
DATABASE_TIMEOUT_SECONDS = 2.0


class LiveResponse(BaseModel):
    status: Literal["alive"] = "alive"


class ReadyResponse(BaseModel):
    status: Literal["ready", "not_ready"]
    database: DatabaseState
    # Só regras é um modo de funcionar, e não uma falha. `reason` diz por quê.
    mode: Literal["full", "rules_only"]
    reason: str | None
    model: str | None
    breaker: str
    version: str
    commit: str | None


async def _database_state() -> DatabaseState:
    """Um banco vazio também não atende: sem personas, ninguém consegue entrar."""
    try:
        async with asyncio.timeout(DATABASE_TIMEOUT_SECONDS):
            if not await ScoreLimitRepository().read_all():
                return "empty"
            if get_settings().demo_mode and not await client_repository.list_demo_personas():
                return "empty"
    except Exception as error:
        # Só o tipo: a mensagem do driver traz o endereço do banco.
        logger.warning("Banco indisponivel na verificacao de prontidao (%s)", type(error).__name__)
        return "unavailable"
    return "ok"


@router.get("/live")
async def live() -> LiveResponse:
    return LiveResponse()


@router.get("/ready", responses={503: {"model": ReadyResponse}})
async def ready(request: Request, response: Response) -> ReadyResponse:
    database = await _database_state()
    if database != "ok":
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    llm = llm_service.gateway.status()
    return ReadyResponse(
        status="ready" if database == "ok" else "not_ready",
        database=database,
        mode=llm["mode"],
        reason=llm["reason"],
        model=llm["model"],
        breaker=llm["breaker"],
        version=request.app.version,
        commit=get_settings().render_git_commit,
    )
