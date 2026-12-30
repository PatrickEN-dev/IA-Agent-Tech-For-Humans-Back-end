"""O limite vê visitantes, e não o proxy.

O resto da suíte roda com ele desligado. Aqui ele está ligado, com a API atrás de um proxy de
mentira: todas as conexões chegam do mesmo endereço, como em produção.
"""

from collections.abc import Iterator

import pytest
from httpx import ASGITransport, AsyncClient
from starlette.requests import HTTPConnection

from src.api.routes import llm_service
from src.config import get_settings
from src.main import app
from src.services import rate_limit
from src.services.rate_limit import limit
from src.services.visitor import CLIENT_IP_HEADER, PROXY_SECRET_HEADER, visitor_key
from src.utils.rate_window import RateWindow, parse_rule
from tests.llm_fakes import Clock, FakeProvider, fake_gateway

PROXY_SECRET = "um-segredo-de-teste-com-mais-de-32-bytes"
PROXY_ADDRESS = "10.17.3.4"
# A rota com o limite mais baixo (5 por minuto) entre as que respondem sem sessão.
LIMITED = "/signup/suggested-cpf"


@pytest.fixture(autouse=True)
def _limits_on(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(get_settings(), "rate_limit_enabled", True)
    monkeypatch.setattr(get_settings(), "proxy_secret", PROXY_SECRET)
    rate_limit.reset()
    yield
    rate_limit.reset()


@pytest.fixture
async def proxy() -> AsyncClient:
    """Um cliente só, com a conexão vinda sempre do endereço do proxy."""
    transport = ASGITransport(app=app, client=(PROXY_ADDRESS, 4321))
    async with AsyncClient(transport=transport, base_url="http://test/api") as opened:
        yield opened


def from_visitor(address: str, secret: str = PROXY_SECRET) -> dict[str, str]:
    return {CLIENT_IP_HEADER: address, PROXY_SECRET_HEADER: secret}


async def hits(client: AsyncClient, times: int, headers: dict[str, str]) -> list[int]:
    return [(await client.get(LIMITED, headers=headers)).status_code for _ in range(times)]


class TestVisitors:
    async def test_seven_visitors_behind_one_proxy_do_not_block_each_other(
        self, proxy: AsyncClient
    ) -> None:
        for number in range(7):
            assert await hits(proxy, 5, from_visitor(f"203.0.113.{number}")) == [200] * 5
        assert await hits(proxy, 1, from_visitor("203.0.113.0")) == [429]
        assert await hits(proxy, 1, from_visitor("203.0.113.99")) == [200]

    @pytest.mark.parametrize(
        "forge",
        [
            lambda n: {CLIENT_IP_HEADER: f"203.0.113.{n}"},
            lambda n: from_visitor(f"203.0.113.{n}", secret="palpite"),
            lambda n: from_visitor(f"203.0.113.{n}", secret=""),
            lambda n: {"X-Forwarded-For": f"203.0.113.{n}", "X-Real-IP": f"203.0.113.{n}"},
            # Com o segredo certo e lixo no lugar do endereço, também não.
            lambda n: from_visitor(f"visitante-{n}"),
        ],
        ids=["sem segredo", "segredo errado", "segredo vazio", "x-forwarded-for", "nao e endereco"],
    )
    async def test_forged_address_creates_no_new_quota(self, proxy: AsyncClient, forge) -> None:
        answers = [(await proxy.get(LIMITED, headers=forge(n))).status_code for n in range(8)]
        assert answers == [200] * 5 + [429] * 3

    async def test_without_a_configured_secret_no_header_is_trusted(
        self, proxy: AsyncClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Segredo vazio dos dois lados é igual, e não pode contar como certo."""
        monkeypatch.setattr(get_settings(), "proxy_secret", "")
        answers = [
            (await proxy.get(LIMITED, headers=from_visitor(f"203.0.113.{n}", ""))).status_code
            for n in range(6)
        ]
        assert answers == [200] * 5 + [429]

    @pytest.mark.parametrize(
        ("first", "second", "same"),
        [
            ("2001:db8:1:2::1", "2001:db8:1:2:ffff::9", True),
            ("2001:db8:1:2::1", "2001:db8:1:3::1", False),
            ("::ffff:203.0.113.7", "203.0.113.7", True),
            (" 203.0.113.7 ", "203.0.113.7", True),
        ],
    )
    def test_one_subscriber_is_one_key(self, first: str, second: str, same: bool) -> None:
        def key(address: str) -> str:
            headers = [
                (name.lower().encode(), value.encode())
                for name, value in from_visitor(address).items()
            ]
            return visitor_key(HTTPConnection({"type": "http", "headers": headers}))

        assert (key(first) == key(second)) is same


class TestAnswer:
    @pytest.mark.parametrize(
        ("language", "text"), [("pt-BR", "Muitas requisições"), ("en", "Too many requests")]
    )
    async def test_429_says_when_to_come_back(
        self, proxy: AsyncClient, language: str, text: str
    ) -> None:
        headers = {**from_visitor("203.0.113.1"), "Accept-Language": language}
        await hits(proxy, 5, headers)
        response = await proxy.get(LIMITED, headers=headers)
        assert response.status_code == 429
        seconds = response.headers["Retry-After"]
        assert 1 <= int(seconds) <= 60
        detail = response.json()["detail"]
        assert detail["code"] == "rate_limited"
        assert detail["message"].startswith(text)
        assert f"{seconds} s" in detail["message"]

    @pytest.mark.parametrize(("language", "text"), [("pt-BR", "Por segurança"), ("en", "For your security")])
    async def test_a_locked_credential_says_when_to_come_back(
        self, proxy: AsyncClient, language: str, text: str
    ) -> None:
        """O outro 429 da API, que não vem do limite de requisições."""
        wrong = {"cpf": "52998224725", "birthdate": "1990-01-01"}
        headers = {"Accept-Language": language}
        for _ in range(3):
            answer = await proxy.post("/triage/authenticate", json=wrong, headers=headers)
            assert answer.status_code == 401
        locked = await proxy.post("/triage/authenticate", json=wrong, headers=headers)
        assert locked.status_code == 429
        window = get_settings().auth_lockout_minutes * 60
        assert window - 30 <= int(locked.headers["Retry-After"]) <= window
        detail = locked.json()["detail"]
        assert (detail["code"], detail["remaining_attempts"]) == ("too_many_attempts", 0)
        assert detail["message"].startswith(text)

    async def test_a_lockout_over_the_api_stays_with_the_visitor(self, proxy: AsyncClient) -> None:
        """A persona é pública, então errar a data dela não pode trancá-la para o vizinho."""
        persona = (await proxy.get("/demo/personas")).json()["personas"][0]
        guess = {"cpf": persona["cpf"], "birthdate": "1901-01-01"}

        async def attempt(visitor: str) -> int:
            answer = await proxy.post(
                "/triage/authenticate", json=guess, headers=from_visitor(visitor)
            )
            return answer.status_code

        assert [await attempt("203.0.113.1") for _ in range(4)] == [401, 401, 401, 429]
        assert await attempt("203.0.113.2") == 401

    async def test_every_route_has_at_least_the_default_limit(
        self, proxy: AsyncClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(get_settings(), "rate_limit_default", "3/minute")
        for path in ("/demo/personas", "/credit/limit", "/rota-que-nao-existe"):
            assert (await proxy.get(path)).status_code != 429
        blocked = await proxy.get("/demo/personas")
        assert blocked.status_code == 429
        assert int(blocked.headers["Retry-After"]) >= 1

    async def test_probes_are_never_limited(
        self, proxy: AsyncClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(get_settings(), "rate_limit_default", "1/minute")
        for path in ("/health", "/health/live", "/health/ready"):
            for _ in range(3):
                assert (await proxy.get(f"http://test{path}")).status_code == 200


class TestSession:
    async def test_changing_address_does_not_renew_the_session_quota(
        self, proxy: AsyncClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(get_settings(), "rate_limit_session", "3/minute")
        session_id = (await proxy.post("/unified/init")).json()["session_id"]
        other = (await proxy.post("/unified/init")).json()["session_id"]

        async def say(session: str, visitor: int) -> int:
            response = await proxy.post(
                "/unified/chat",
                json={"session_id": session, "message": "oi"},
                headers=from_visitor(f"203.0.113.{visitor}"),
            )
            return response.status_code

        assert [await say(session_id, n) for n in range(5)] == [200, 200, 200, 429, 429]
        assert await say(other, 9) == 200

    async def test_other_routes_do_not_spend_the_chat_quota(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """O simulador consulta a cada movimento do controle, com a sessão no cabeçalho."""
        monkeypatch.setattr(get_settings(), "rate_limit_session", "1/minute")

        @limit("simulate")
        async def simulate(request: HTTPConnection) -> str:
            return "ok"

        headers = [(b"x-session-id", b"uma-sessao")]
        request = HTTPConnection({"type": "http", "headers": headers, "client": ("203.0.113.1", 1)})
        assert [await simulate(request=request) for _ in range(5)] == ["ok"] * 5

    async def test_an_address_lookup_is_limited(
        self, proxy: AsyncClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Cada consulta vira uma chamada à BrasilAPI. Um CEP inválido não sai para a rede."""
        monkeypatch.setattr(get_settings(), "rate_limit_address", "2/minute")
        answers = [(await proxy.get("/address/123")).status_code for _ in range(3)]
        assert answers == [404, 404, 429]


class TestModelCalls:
    async def test_global_limit_turns_the_model_off_and_not_the_assistant(self) -> None:
        clock = Clock()
        provider = FakeProvider()
        gateway = fake_gateway(provider, clock=clock, llm_calls_per_minute=2)
        texts = ["preciso de um help", "tenho uma questão", "me explica um negócio"]
        answers = [await gateway.classify(text, locale="pt-BR") for text in texts]
        assert [answer is not None for answer in answers] == [True, True, False]
        assert len(provider.prompts) == 2
        assert gateway.status()["reason"] == "rate_limited"

        clock.now += 60
        assert await gateway.classify(texts[2], locale="pt-BR") is not None
        assert gateway.status()["mode"] == "full"


    async def test_zero_calls_is_a_model_turned_off(
        self, proxy: AsyncClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Zero deixava passar uma chamada e, um minuto depois, derrubava a sonda do Render."""
        clock = Clock()
        provider = FakeProvider()
        gateway = fake_gateway(provider, clock=clock, llm_calls_per_minute=0)
        monkeypatch.setattr(llm_service, "gateway", gateway)
        for _ in range(3):
            assert await gateway.classify("preciso de um help", locale="pt-BR") is None
            ready = await proxy.get("http://test/health/ready")
            assert (ready.status_code, ready.json()["reason"]) == (200, "rate_limited")
            clock.now += 61
        assert provider.prompts == []


class TestWindow:
    def test_slides_instead_of_resetting(self) -> None:
        """Janela fixa deixaria passar o dobro: metade no fim de um minuto, metade no seguinte."""
        clock = Clock()
        window = RateWindow(2, 60, clock=clock)
        assert window.hit("a") == 0
        clock.now += 50
        assert window.hit("a") == 0
        clock.now += 5
        assert window.hit("a") == pytest.approx(5)
        clock.now += 5
        assert window.hit("a") == 0
        assert window.hit("a") == pytest.approx(50)

    def test_refusals_do_not_extend_the_wait(self) -> None:
        clock = Clock()
        window = RateWindow(1, 60, clock=clock)
        window.hit("a")
        for _ in range(10):
            window.hit("a")
        clock.now += 60
        assert window.hit("a") == 0

    @pytest.mark.parametrize("nothing", [0, -1])
    def test_a_limit_of_zero_never_lets_one_in(self, nothing: int) -> None:
        clock = Clock()
        window = RateWindow(nothing, 60, clock=clock)
        for _ in range(3):
            assert window.hit("a") == 60
            clock.now += 61

    def test_memory_is_bounded(self) -> None:
        window = RateWindow(1, 60, clock=Clock(), max_keys=3)
        for number in range(100):
            window.hit(str(number))
        assert len(window._events) == 3

    @pytest.mark.parametrize("rule", ["", "60", "60/minuto", "0/minute", "-1/minute", "a/minute"])
    def test_unreadable_rule_is_an_error(self, rule: str) -> None:
        with pytest.raises(ValueError, match="Limite invalido"):
            parse_rule(rule)

    def test_a_misspelled_rule_stops_the_boot(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Inclusive com o limite desligado: ele volta a valer sem ninguém reler a regra."""
        monkeypatch.setattr(get_settings(), "rate_limit_enabled", False)
        rate_limit.check_rules()
        monkeypatch.setattr(get_settings(), "rate_limit_session", "40/minuto")
        with pytest.raises(ValueError, match="Limite invalido"):
            rate_limit.check_rules()

    def test_an_endpoint_without_request_is_refused_at_import(self) -> None:
        async def endpoint() -> None: ...

        with pytest.raises(TypeError, match="request"):
            limit("chat")(endpoint)
