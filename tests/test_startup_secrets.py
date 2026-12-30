"""Um segredo que alguém consegue adivinhar não assina token de cliente."""

import os
import secrets
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import jwt
import pytest
from httpx import AsyncClient
from pydantic import ValidationError

from src.config import Settings, is_guessable
from tests.conftest import TEST_CPF

ROOT = Path(__file__).resolve().parent.parent
STRONG = secrets.token_urlsafe(48)
# Os dois já estiveram neste repositório: quem lê o histórico assina um token com eles.
PUBLISHED = ["dev-secret-key-change-in-production", "your-super-secret-key-change-in-production"]
WEAK = [
    *PUBLISHED,
    "",
    "curto-demais",
    # O mesmo exemplo, como ele chega de um `docker run --env-file` ou de um painel.
    f'"{PUBLISHED[1]}"',
    f"{PUBLISHED[1]}\n",
    PUBLISHED[1].upper(),
    "change-me-change-me-change-me-change-me",
    " " * 48,
    "a" * 48,
    "0123" * 12,
]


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


def test_a_drawn_secret_is_never_refused() -> None:
    """O comando do runbook, e os outros jeitos comuns de sortear."""
    draws = [secrets.token_urlsafe(48), secrets.token_urlsafe(32), secrets.token_hex(32)] * 500
    assert [value for value in draws if is_guessable(value)] == []


@pytest.mark.parametrize("secret", ["curto", "my-proxy-secret-my-proxy-secret-123456", "x" * 48])
def test_a_guessable_proxy_secret_is_refused_in_any_mode(secret: str) -> None:
    with pytest.raises(ValidationError, match="PROXY_SECRET"):
        Settings(_env_file=None, demo_mode=True, proxy_secret=secret)


def test_a_pasted_line_break_does_not_split_the_two_sides(monkeypatch: pytest.MonkeyPatch) -> None:
    """O cabeçalho HTTP chega sem a quebra, e a comparação com a variável nunca bateria."""
    monkeypatch.setenv("PROXY_SECRET", f"{STRONG}\n")
    assert Settings(_env_file=None).proxy_secret == STRONG


@pytest.mark.parametrize(
    ("name", "value"),
    [
        # Assina sem segredo, ou com um par de chaves que não existe: todo login daria erro 500.
        ("jwt_algorithm", "none"),
        ("jwt_algorithm", "RS256"),
        ("jwt_expiration_minutes", 0),
        ("max_body_bytes", 0),
        ("llm_calls_per_minute", -1),
        # Sem sessão, sem cópia ou com prazo zero, ninguém passa da primeira mensagem.
        ("max_live_sessions", 0),
        ("sandbox_max_live", 0),
        ("sandbox_ttl_minutes", 0),
        ("session_ttl_minutes", 0),
        ("session_max_minutes", 0),
        ("action_ttl_minutes", 0),
        ("max_auth_attempts", 0),
    ],
)
def test_a_setting_that_breaks_every_request_stops_the_boot(name: str, value: object) -> None:
    with pytest.raises(ValidationError, match=name):
        Settings(_env_file=None, jwt_secret_key=STRONG, **{name: value})


@pytest.mark.parametrize(
    ("url", "fix"),
    [
        # Como o Render, o Neon e o Supabase entregam o endereço.
        ("postgres://ana:s3nha-do-banco@host/base", r"postgresql\+asyncpg://"),
        ("postgresql://ana:s3nha-do-banco@host/base", r"postgresql\+asyncpg://"),
        ("postgresql+asyncpg://ana:s3nha-do-banco@host/base?sslmode=require", "ssl=require"),
        ("postgresql+asyncpg://ana:s3nha-do-banco@h/b?ssl=require&channel_binding=require", "ssl="),
        ("", r"postgresql\+asyncpg://"),
    ],
)
def test_a_database_address_that_cannot_open_says_what_to_write(url: str, fix: str) -> None:
    with pytest.raises(ValidationError, match=f"DATABASE_URL.*{fix}") as error:
        Settings(_env_file=None, database_url=url)
    assert "s3nha-do-banco" not in str(error.value)


@pytest.mark.parametrize(
    "url",
    [
        "postgresql+asyncpg://ana:sslmode=@host/base?ssl=require",
        "sqlite+aiosqlite:///./data/banco_agil.db",
    ],
)
def test_a_good_database_address_is_kept(url: str) -> None:
    assert Settings(_env_file=None, database_url=url).database_url == url


def test_fewer_copies_than_sessions_stops_the_boot() -> None:
    """Subia sem aviso, e a conta sumia de uma conversa aberta quando a demonstração enchia."""
    with pytest.raises(ValidationError, match=r"SANDBOX_MAX_LIVE \(200\).*MAX_LIVE_SESSIONS \(500\)"):
        Settings(_env_file=None, sandbox_max_live=200)
    with pytest.raises(ValidationError, match="SANDBOX_MAX_LIVE"):
        Settings(_env_file=None, max_live_sessions=1000)
    assert Settings(_env_file=None, sandbox_max_live=80, max_live_sessions=80).sandbox_max_live == 80
    # Fora da demonstração não há cópias, e o número não protege ninguém.
    Settings(_env_file=None, demo_mode=False, jwt_secret_key=STRONG, sandbox_max_live=200)


@pytest.mark.parametrize("secret", [PUBLISHED[1], f'"{PUBLISHED[1]}"'])
def test_the_process_does_not_start_with_the_placeholder(secret: str) -> None:
    environment = {
        **os.environ,
        "DEMO_MODE": "false",
        "JWT_SECRET_KEY": secret,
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
        *(_token(secret, exp=later) for secret in PUBLISHED),
        _token(test_settings.jwt_secret_key),
        _token(test_settings.jwt_secret_key, exp=datetime.now(UTC) - timedelta(seconds=1)),
        {"Authorization": f"Bearer {unsigned}"},
    ]
    for headers in refused:
        assert (await client.get("/credit/limit", headers=headers)).status_code == 401
