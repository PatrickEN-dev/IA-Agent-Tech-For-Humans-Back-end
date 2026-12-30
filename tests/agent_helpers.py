"""Um assistente externo de verdade: o cliente oficial de MCP, pelo HTTP do app, sem rede."""

import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from decimal import Decimal

import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from src.api.services import client_repository
from src.conversation.session import Session, session_store
from src.main import app, mcp_channel
from tests.conftest import ChatClient

# O Host que os testes usam: o do endereço público, que o servidor aceita sozinho.
MCP_URL = "http://localhost:8000/mcp"
# O aperto de mão de 2025-11-25 e a revisão de 2026-07-28, que não tem um.
PROTOCOLS = ["legacy", "2026-07-28"]


@asynccontextmanager
async def mcp_running() -> AsyncGenerator[None, None]:
    """O servidor de pé, como o `lifespan` o deixa.

    Em uma tarefa só dele: o pytest abre e fecha uma fixture em tarefas diferentes, e o grupo de
    tarefas do SDK exige que quem abriu feche.
    """
    ready, done = asyncio.Event(), asyncio.Event()

    async def hold() -> None:
        async with mcp_channel(app):
            ready.set()
            await done.wait()

    holder = asyncio.create_task(hold())
    await asyncio.wait_for(ready.wait(), timeout=10)
    try:
        yield
    finally:
        done.set()
        await holder


def live(client: ChatClient, session_id: str) -> Session:
    session = session_store.get(client.current_session(session_id))
    assert session is not None
    return session


def as_customer(client: ChatClient, session_id: str) -> dict[str, str]:
    return {"X-Session-Id": client.current_session(session_id)}


async def grant(client: ChatClient, session_id: str, max_amount: float = 12000) -> dict:
    body = {"session_id": session_id, "max_amount": max_amount}
    response = await client.post("/agent-access", json=body)
    assert response.status_code == 200, response.text
    return response.json()


async def access(client: ChatClient, session_id: str) -> dict:
    response = await client.get("/agent-access", headers=as_customer(client, session_id))
    assert response.status_code == 200, response.text
    return response.json()


async def revoke(client: ChatClient, session_id: str) -> None:
    response = await client.delete("/agent-access", headers=as_customer(client, session_id))
    assert response.status_code == 204


async def snapshot(client: ChatClient, session_id: str) -> dict:
    response = await client.get("/unified/session", headers=as_customer(client, session_id))
    assert response.status_code == 200
    return response.json()


async def limit_of(cpf: str) -> Decimal:
    customer = await client_repository.get_by_cpf(cpf)
    assert customer is not None
    return customer.limite_atual


def http(token: str | None = None, **headers: str) -> httpx2.AsyncClient:
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), headers=headers)


@asynccontextmanager
async def assistant(token: str, mode: str = "2026-07-28") -> AsyncGenerator[Client, None]:
    async with http(token) as transport:
        channel = streamable_http_client(MCP_URL, http_client=transport)
        async with Client(channel, mode=mode) as connected:
            yield connected


def said(result) -> str:
    """O texto que o modelo lê, seja resposta ou erro."""
    return "\n".join(block.text for block in result.content)
