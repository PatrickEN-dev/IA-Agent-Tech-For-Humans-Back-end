"""O que toda resposta tem e o que nenhuma resposta conta: tamanho, cabeçalhos, CORS e erros."""

import io
import json
import logging
from collections.abc import AsyncIterator, Iterator

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from src.api.middleware import DRAIN_BYTES, install_middleware
from src.config import Settings, get_settings
from src.services.address_service import AddressService
from src.services.demo_service import DemoService
from src.utils.logging_config import (
    JsonFormatter,
    RequestIdFilter,
    SafeFormatter,
    mask_personal_data,
    safe_traceback,
)

EVIL = "https://evil.example"


@pytest.fixture
def log() -> Iterator[io.StringIO]:
    """O log de produção (JSON), em memória."""
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonFormatter())
    handler.addFilter(RequestIdFilter())
    logging.getLogger().addHandler(handler)
    yield stream
    logging.getLogger().removeHandler(handler)


class TestBody:
    async def test_declared_size_is_refused(self, client: AsyncClient) -> None:
        response = await client.post(
            "/unified/chat", json={"message": "x" * get_settings().max_body_bytes}
        )
        assert response.status_code == 413
        assert response.json()["detail"]["code"] == "body_too_large"
        assert len(response.content) < 500

    @pytest.mark.parametrize("declared", ["9" * 16, "9" * 5000, "-1", "+2", "abc"])
    async def test_a_nonsense_size_is_refused_and_not_a_crash(
        self, client: AsyncClient, declared: str
    ) -> None:
        response = await client.post(
            "/unified/init", content=b"{}", headers={"Content-Length": declared}
        )
        assert response.status_code == 413

    async def test_the_limit_is_exact(self, client: AsyncClient) -> None:
        message = b'{"message":"oi"}'
        for extra, status in ((0, 200), (1, 413)):
            padding = b" " * (get_settings().max_body_bytes - len(message) + extra)
            response = await client.post(
                "/unified/chat",
                content=padding + message,
                headers={"Content-Type": "application/json"},
            )
            assert response.status_code == status

    async def test_undeclared_size_is_counted(self, client: AsyncClient) -> None:
        """Sem `Content-Length`, como em um envio em pedaços."""
        sent = 0

        async def endless() -> AsyncIterator[bytes]:
            nonlocal sent
            while True:
                sent += 1
                yield b"x" * 8192

        response = await client.post("/unified/chat", content=endless())
        assert response.status_code == 413
        # Um pouco além do limite ainda é lido e descartado, para a resposta chegar; depois, não.
        assert sent * 8192 <= get_settings().max_body_bytes + DRAIN_BYTES + 2 * 8192

    async def test_body_in_pieces_arrives_whole(self, client: AsyncClient) -> None:
        async def pieces() -> AsyncIterator[bytes]:
            for piece in (b'{"mess', b'age": ', b'"oi"}'):
                yield piece

        response = await client.post(
            "/unified/chat", content=pieces(), headers={"Content-Type": "application/json"}
        )
        assert response.status_code == 200


class TestHeaders:
    @pytest.mark.parametrize(
        ("method", "path", "status"),
        [
            ("GET", "http://test/health", 200),
            ("GET", "/demo/personas", 200),
            ("GET", "/nao-existe", 404),
            ("GET", "/credit/limit", 401),
            ("POST", "/unified/chat", 422),
        ],
    )
    async def test_every_answer_has_them(
        self, client: AsyncClient, method: str, path: str, status: int
    ) -> None:
        response = await client.request(method, path)
        assert response.status_code == status
        headers = response.headers
        assert headers["X-Content-Type-Options"] == "nosniff"
        assert headers["X-Frame-Options"] == "DENY"
        assert headers["Referrer-Policy"] == "no-referrer"
        assert headers["Cache-Control"] == "no-store"
        assert headers["Content-Security-Policy"].startswith("default-src 'none'")
        assert "max-age=" in headers["Strict-Transport-Security"]
        assert headers["X-Request-ID"]

    async def test_the_swagger_page_still_opens(self, root_client: AsyncClient) -> None:
        response = await root_client.get("/docs")
        assert response.status_code == 200
        assert "Content-Security-Policy" not in response.headers

    @pytest.mark.parametrize(
        "value",
        ["curto", "x" * 65, "abc] | forjado [x", "a" * 50_000, "é" * 10, "52998224725", "1991-02-03"],
    )  # fmt: skip
    async def test_a_malformed_request_id_is_replaced(
        self, root_client: AsyncClient, value: str
    ) -> None:
        response = await root_client.get("/health", headers={"X-Request-ID": value.encode()})
        assert response.headers["X-Request-ID"] != value
        assert response.headers["X-Request-ID"].isalnum()
        assert len(response.headers["X-Request-ID"]) == 12


class TestCors:
    async def test_closed_by_default(self, client: AsyncClient) -> None:
        preflight = await client.options(
            "/unified/chat",
            headers={"Origin": EVIL, "Access-Control-Request-Method": "POST"},
        )
        plain = await client.get("/demo/personas", headers={"Origin": EVIL, "Cookie": "a=b"})
        for response in (preflight, plain):
            assert not [name for name in response.headers if name.startswith("access-control")]
        assert Settings.model_fields["cors_origins"].default == ""

    @pytest.mark.parametrize(
        ("allowed", "origin", "answer"),
        [
            ("https://front.example", "https://front.example", "https://front.example"),
            ("https://front.example", EVIL, None),
            ("*", EVIL, "*"),
        ],
    )
    async def test_opened_origins_never_get_credentials(
        self, allowed: str, origin: str, answer: str | None
    ) -> None:
        app = FastAPI()
        install_middleware(app, Settings(_env_file=None, cors_origins=allowed))
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as opened:
            response = await opened.get("/", headers={"Origin": origin})
        assert response.headers.get("Access-Control-Allow-Origin") == answer
        assert "Access-Control-Allow-Credentials" not in response.headers


PERSONAL = ["Fulana de Teste", "11144477735", "111.444.777-35", "1991-02-03", "fulana@example.com"]


def _fail(*_args: object) -> None:
    try:
        raise KeyError(PERSONAL[0])
    except KeyError as cause:
        raise RuntimeError(f"[parameters: {PERSONAL}]") from cause


class TestCrash:
    async def test_answer_and_log_say_nothing_about_the_customer(
        self, client: AsyncClient, log: io.StringIO, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(DemoService, "list_personas", _fail)
        response = await client.get("/demo/personas", headers={"X-Request-ID": "trace-1234"})
        assert response.status_code == 500
        assert response.json() == {"detail": "Erro interno. Tente novamente em instantes."}
        # A resposta de erro saía por fora do middleware, sem id e sem cabeçalho nenhum.
        assert response.headers["X-Request-ID"] == "trace-1234"
        assert response.headers["X-Content-Type-Options"] == "nosniff"

        line = next(line for line in log.getvalue().splitlines() if "Unhandled error" in line)
        entry = json.loads(line)
        assert entry["request_id"] == "trace-1234"
        assert entry["message"].startswith("Unhandled error on GET ")
        assert entry["message"].endswith("/demo/personas")
        # O que sobra ainda serve para achar o defeito: tipos, arquivo, linha e função.
        for expected in ("builtins.RuntimeError", "builtins.KeyError", "in _fail", "routes.py"):
            assert expected in entry["exception"]
        for value in PERSONAL:
            assert value not in log.getvalue()

    async def test_the_path_is_logged_without_its_values(
        self, client: AsyncClient, log: io.StringIO, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(AddressService, "lookup", _fail)
        assert (await client.get("/address/01310100")).status_code == 500
        assert "/address/{cep}" in log.getvalue()
        assert "01310100" not in log.getvalue()


class TestLogMask:
    def test_formats_with_personal_data(self) -> None:
        text = "cpf 11144477735 ou 111.444.777-35, 03/02/1991, 1991-02-03, fulana@example.com"
        assert mask_personal_data(text) == "cpf [cpf] ou [cpf], [date], [date], [email]"

    @pytest.mark.parametrize(
        "text",
        ["publicadas em 2026-12-29 10:00:00", "R$ 15.000,00", "score 750", "BA-20261230-0042",
         "111.***.***-35", "protocolo 1234567890123456"],
    )  # fmt: skip
    def test_the_rest_stays_readable(self, text: str) -> None:
        assert mask_personal_data(text) == text

    @pytest.mark.parametrize("formatter", [SafeFormatter("%(message)s"), JsonFormatter()])
    def test_message_and_extra_fields_are_masked(self, formatter: logging.Formatter) -> None:
        record = logging.makeLogRecord({"msg": "conta de %s", "args": ("fulana@example.com",)})
        record.email = "fulana@example.com"
        assert "fulana" not in formatter.format(record)

    @pytest.mark.parametrize("request_id", ["a12345678901", "0f8c2b1e-1234-4321-8888-12345678901a"])
    @pytest.mark.parametrize(
        "formatter", [SafeFormatter("[%(request_id)s] %(message)s"), JsonFormatter()]
    )
    def test_a_request_id_is_never_masked(
        self, formatter: logging.Formatter, request_id: str
    ) -> None:
        """Onze dígitos seguidos num id sorteado são comuns: um caso em cada 240."""
        record = logging.makeLogRecord({"msg": "cpf 11144477735", "request_id": request_id})
        line = formatter.format(record)
        assert request_id in line
        assert "11144477735" not in line

    def test_masked_fields_are_still_json(self) -> None:
        fields = {
            "cpf": 11144477735,
            "elapsed": 0.12345678901,
            "people": [{"email": "fulana@example.com"}],
            "turns": 7,
            "used": True,
        }
        entry = json.loads(JsonFormatter().format(logging.makeLogRecord({"msg": "m", **fields})))
        assert entry["cpf"] == "[cpf]"
        assert "fulana" not in str(entry["people"])
        assert (entry["elapsed"], entry["turns"], entry["used"]) == (0.12345678901, 7, True)

    def test_a_loop_of_causes_ends(self) -> None:
        first, second = ValueError("a"), ValueError("b")
        first.__cause__, second.__cause__ = second, first
        assert safe_traceback(first).count("builtins.ValueError") == 2
