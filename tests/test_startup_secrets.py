"""Um segredo que está escrito no repositório não assina token de cliente."""

import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import jwt
import pytest
from httpx import AsyncClient
from pydantic import ValidationError

from src.config import PUBLISHED_JWT_SECRETS, Settings
from tests.conftest import TEST_CPF

ROOT = Path(__file__).resolve().parent.parent
STRONG = "s" * 48
WEAK = [*sorted(PUBLISHED_JWT_SECRETS), "", "curto-demais"]


@pytest.mark.parametrize("secret", WEAK)
def test_weak_secret_stops_the_boot_outside_demo_mode(secret: str) -> None:
    with pytest.raises(ValidationError, match="JWT_SECRET_KEY") as error:
        Settings(
            _env_file=None, demo_mode=False, jwt_secret_key=secret, openai_api_key="sk-nao-vaze"
        )
    # O Pydantic repete a entrada no erro, e o log do boot ganharia as chaves de API.
    assert "sk-nao-vaze" not in str(error.value)


@pytest.mark.parametrize("secret", WEAK)
def test_demo_mode_draws_a_new_secret_each_boot(secret: str) -> None:
    drawn = [Settings(_env_file=None, demo_mode=True, jwt_secret_key=secret) for _ in range(2)]
    assert drawn[0].jwt_secret_key != drawn[1].jwt_secret_key
    for settings in drawn:
        assert settings.jwt_secret_was_drawn
        assert settings.jwt_secret_key != secret
        assert len(settings.jwt_secret_key) >= 48


@pytest.mark.parametrize("demo", [True, False])
def test_a_real_secret_is_kept(demo: bool) -> None:
    settings = Settings(_env_file=None, demo_mode=demo, jwt_secret_key=STRONG)
    assert (settings.jwt_secret_key, settings.jwt_secret_was_drawn) == (STRONG, False)


def test_a_short_proxy_secret_is_refused_in_any_mode() -> None:
    with pytest.raises(ValidationError, match="PROXY_SECRET"):
        Settings(_env_file=None, demo_mode=True, proxy_secret="curto")


def test_the_process_does_not_start_with_the_placeholder() -> None:
    environment = {
        **os.environ,
        "DEMO_MODE": "false",
        "JWT_SECRET_KEY": "your-super-secret-key-change-in-production",
        "OPENAI_API_KEY": "sk-nao-vaze",
    }
    boot = subprocess.run(
        [sys.executable, "-c", "import src.main"],
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert boot.returncode != 0
    assert "JWT_SECRET_KEY" in boot.stderr
    assert "sk-nao-vaze" not in boot.stderr


def _token(secret: str, **claims: object) -> dict[str, str]:
    return {"Authorization": f"Bearer {jwt.encode({'sub': TEST_CPF, **claims}, secret)}"}


async def test_forged_and_eternal_tokens_are_refused(
    client: AsyncClient, test_settings: Settings, valid_token: str
) -> None:
    later = datetime.now(UTC) + timedelta(days=3650)
    good = {"Authorization": f"Bearer {valid_token}"}
    assert (await client.get("/credit/limit", headers=good)).status_code == 200

    unsigned = jwt.encode({"sub": TEST_CPF, "exp": later}, "", algorithm="none")
    refused = [
        *(_token(secret, exp=later) for secret in sorted(PUBLISHED_JWT_SECRETS)),
        _token(test_settings.jwt_secret_key),
        _token(test_settings.jwt_secret_key, exp=datetime.now(UTC) - timedelta(seconds=1)),
        {"Authorization": f"Bearer {unsigned}"},
    ]
    for headers in refused:
        assert (await client.get("/credit/limit", headers=headers)).status_code == 401
