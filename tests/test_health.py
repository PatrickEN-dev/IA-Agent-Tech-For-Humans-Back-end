"""As duas sondas: o processo está vivo, e ele consegue atender?"""

import asyncio
from contextlib import asynccontextmanager

import pytest
from httpx import AsyncClient

from src.main import app


async def test_ready_when_the_database_has_data(root_client: AsyncClient) -> None:
    response = await root_client.get("/health/ready")
    assert response.status_code == 200
    body = response.json()
    assert (body["status"], body["database"], body["mode"]) == ("ready", "ok", "rules_only")
    assert body["version"] == app.version


def _database(monkeypatch: pytest.MonkeyPatch, answer) -> None:
    """Troca a única porta das sondas para o banco."""

    @asynccontextmanager
    async def session_scope():
        await answer()
        yield

    monkeypatch.setattr("src.api.health_routes.session_scope", session_scope)


async def test_live_never_touches_the_database(
    root_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def down() -> None:
        raise ConnectionError("postgres://user:secret@db")

    _database(monkeypatch, down)
    live = await root_client.get("/health/live")
    assert (live.status_code, live.json()) == (200, {"status": "alive"})

    ready = await root_client.get("/health/ready")
    assert ready.status_code == 503
    assert (ready.json()["status"], ready.json()["database"]) == ("not_ready", "unavailable")
    assert "secret" not in ready.text


async def test_hanging_database_does_not_hang_the_answer(
    root_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def forever() -> None:
        await asyncio.sleep(60)

    monkeypatch.setattr("src.api.health_routes.DATABASE_TIMEOUT_SECONDS", 0.05)
    _database(monkeypatch, forever)
    response = await root_client.get("/health/ready")
    assert (response.status_code, response.json()["database"]) == (503, "unavailable")
