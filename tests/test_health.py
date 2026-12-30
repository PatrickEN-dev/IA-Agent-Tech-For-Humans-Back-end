"""As duas sondas: o processo está vivo, e ele consegue atender?"""

import asyncio

import pytest
from httpx import AsyncClient

from src.api.services import client_repository
from src.db.repositories import ScoreLimitRepository
from src.main import app


async def test_ready_when_the_database_has_data(root_client: AsyncClient) -> None:
    response = await root_client.get("/health/ready")
    assert response.status_code == 200
    body = response.json()
    assert (body["status"], body["database"], body["mode"]) == ("ready", "ok", "rules_only")
    assert body["version"] == app.version


async def test_live_never_touches_the_database(
    root_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def down(self) -> None:
        raise ConnectionError("postgres://user:secret@db")

    monkeypatch.setattr(ScoreLimitRepository, "read_all", down)
    live = await root_client.get("/health/live")
    assert (live.status_code, live.json()) == (200, {"status": "alive"})

    ready = await root_client.get("/health/ready")
    assert ready.status_code == 503
    assert (ready.json()["status"], ready.json()["database"]) == ("not_ready", "unavailable")
    assert "secret" not in ready.text


async def test_empty_bank_is_not_ready(
    root_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def nobody() -> list:
        return []

    monkeypatch.setattr(client_repository, "list_demo_personas", nobody)
    response = await root_client.get("/health/ready")
    assert (response.status_code, response.json()["database"]) == (503, "empty")


async def test_hanging_database_does_not_hang_the_answer(
    root_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def forever(self) -> None:
        await asyncio.sleep(60)

    monkeypatch.setattr("src.api.health_routes.DATABASE_TIMEOUT_SECONDS", 0.05)
    monkeypatch.setattr(ScoreLimitRepository, "read_all", forever)
    response = await root_client.get("/health/ready")
    assert (response.status_code, response.json()["database"]) == (503, "unavailable")
