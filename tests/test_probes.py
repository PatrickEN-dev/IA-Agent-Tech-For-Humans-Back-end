"""As sondas não podem dizer que está tudo bem quando ninguém consegue ser atendido."""

import pytest
from httpx import AsyncClient
from sqlalchemy import delete

from src.config import get_settings
from src.db.models import ScoreLimitModel
from src.db.session import dispose_engine, session_scope
from src.main import APP_VERSION


async def test_ready_describes_what_is_running(
    root_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "render_git_commit", "abc1234")
    response = await root_client.get("/health/ready")
    assert response.status_code == 200
    assert response.json() == {
        "status": "ready",
        "database": "ok",
        "mode": "rules_only",
        "reason": "disabled",
        "model": None,
        "breaker": "disabled",
        "visitor_address": "connection",
        "version": APP_VERSION,
        "commit": "abc1234",
    }


async def test_a_bank_without_its_seed_is_not_ready(root_client: AsyncClient) -> None:
    async with session_scope() as session:
        await session.execute(delete(ScoreLimitModel))
    response = await root_client.get("/health/ready")
    assert response.status_code == 503
    assert (response.json()["status"], response.json()["database"]) == ("not_ready", "empty")
    assert (await root_client.get("/health/live")).status_code == 200


async def test_an_unreachable_database_is_not_ready(
    root_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    await dispose_engine()
    unreachable = "postgresql+asyncpg://ninguem@127.0.0.1:1/banco"
    monkeypatch.setattr(get_settings(), "database_url", unreachable)
    try:
        response = await root_client.get("/health/ready")
        live = await root_client.get("/health/live")
    finally:
        await dispose_engine()
    assert response.status_code == 503
    assert response.json()["database"] == "unavailable"
    assert "127.0.0.1" not in response.text
    assert live.json() == {"status": "alive"}
