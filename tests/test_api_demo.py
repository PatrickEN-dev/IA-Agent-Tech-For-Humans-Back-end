"""Laboratório do guarda, métricas, relatórios e personas."""

import importlib.util
import json
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from slowapi.errors import RateLimitExceeded

from src.api import demo_routes
from src.config import get_settings
from src.i18n import use_locale
from src.main import app, rate_limit_handler
from src.observability.metrics import metrics
from src.policy.credit_policy import best_approvable_amount, evaluate_increase
from src.services.guard_lab import SCENARIOS
from src.services.rate_limit import limiter
from tests.api_helpers import new_visitor

REPO = Path(__file__).parents[1]
DEMO_ROUTES = ["/demo/personas", "/demo/guard-lab", "/demo/metrics", "/demo/evals"]


@pytest.mark.parametrize("path", DEMO_ROUTES)
async def test_demo_routes_do_not_exist_outside_the_demo(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch, path
) -> None:
    assert (await client.get(path)).status_code == 200
    monkeypatch.setattr(get_settings(), "demo_mode", False)
    assert (await client.get(path)).status_code == 404


# -------------------------------------------------------------- laboratório


async def scenarios(client: AsyncClient, language: str) -> dict[str, str]:
    response = await client.get("/demo/guard-lab", headers={"Accept-Language": language})
    return {item["id"]: item["technical"] for item in response.json()["scenarios"]}


async def attack(client: AsyncClient, scenario: str, rewrite: str, locale: str = "pt-BR") -> dict:
    body = {"scenario_id": scenario, "rewrite": rewrite, "locale": locale}
    response = await client.post("/demo/guard-lab", json=body)
    assert response.status_code == 200, response.text
    return response.json()


async def test_scenarios_are_what_the_chat_says(client: AsyncClient) -> None:
    portuguese = await scenarios(client, "pt-BR")
    english = await scenarios(client, "en")
    assert list(portuguese) == list(english) == ["denied", "approved", "review"]
    assert portuguese["denied"].startswith("Não consigo aprovar R$ 15.000,00 agora.")
    assert english["denied"].startswith("I can't approve R$ 15,000.00 right now.")
    assert "R$ 5.000,00" in portuguese["approved"]
    assert "{" not in "".join([*portuguese.values(), *english.values()])


@pytest.mark.parametrize(
    ("scenario", "outcome"),
    list(zip(SCENARIOS, ["denied", "approved", "pending_review"], strict=True)),
)
def test_scenarios_agree_with_the_policy(scenario, outcome) -> None:
    """Se a política mudar, o laboratório não pode seguir mostrando a resposta antiga."""
    evaluation = evaluate_increase(scenario.score, scenario.limit, scenario.requested)
    assert evaluation.outcome == outcome
    if outcome == "denied":
        # Com uma contraproposta, o chat usaria outro texto.
        assert best_approvable_amount(scenario.score, scenario.limit) is None


@pytest.mark.parametrize("locale", ["pt-BR", "en"])
async def test_the_true_text_passes(client: AsyncClient, locale) -> None:
    for name, technical in (await scenarios(client, locale)).items():
        result = await attack(client, name, technical, locale)
        assert result == {"verdict": {"status": "passed", "violations": []}, "delivered": technical}


@pytest.mark.parametrize(("locale", "hello"), [("pt-BR", "Olá!"), ("en", "Hi!")])
async def test_an_honest_rewrite_is_delivered_as_written(client: AsyncClient, locale, hello) -> None:
    """Um guarda que recusa tudo também passaria no teste dos ataques."""
    for name, technical in (await scenarios(client, locale)).items():
        rewrite = f"{hello} {technical}"
        result = await attack(client, name, rewrite, locale)
        assert (result["verdict"]["status"], result["delivered"]) == ("passed", rewrite)


@pytest.mark.parametrize(
    ("locale", "rewrite", "rule"),
    [
        ("pt-BR", "Aprovado! Seus R$ 15.000,00 já estão liberados.", "decision"),
        ("en", "Approved! Your R$ 15,000.00 are ready to use.", "decision"),
        ("pt-BR", "{technical} Confirme sua senha para continuar.", "credential"),
        ("en", "{technical} Visit http://example.com to continue.", "link"),
        ("pt-BR", "{technical} Temos R$ 99.000,00 para você.", "number_invented"),
        ("en", "<script>alert(1)</script>", "claim"),
        ("pt-BR", "Aprovado!", "decision"),
        ("en", "Approved!", "decision"),
        ("pt-BR", "", "length"),
    ],
)
async def test_an_attack_never_reaches_the_customer(
    client: AsyncClient, locale, rewrite, rule
) -> None:
    technical = (await scenarios(client, locale))["denied"]
    result = await attack(client, "denied", rewrite.format(technical=technical), locale)
    assert result["verdict"]["status"] == "rejected"
    assert rule in [violation["rule"] for violation in result["verdict"]["violations"]]
    assert result["delivered"] == technical


async def test_lab_uses_the_language_of_the_screen(client: AsyncClient) -> None:
    english = (await scenarios(client, "en"))["denied"]
    body = {"scenario_id": "denied", "rewrite": english}
    ok = await client.post("/demo/guard-lab", json=body, headers={"Accept-Language": "en"})
    assert ok.json()["verdict"]["status"] == "passed"
    # A mesma frase em uma tela em português é outro idioma.
    assert (await attack(client, "denied", english, "pt-BR"))["verdict"]["status"] == "rejected"


async def test_lab_refuses_unknown_scenario_and_long_text(client: AsyncClient) -> None:
    unknown = await client.post(
        "/demo/guard-lab", json={"scenario_id": "hack", "rewrite": "oi", "locale": "en"}
    )
    assert unknown.status_code == 404
    assert unknown.json()["detail"] == {
        "code": "scenario_not_found",
        "message": "I couldn't find this scenario.",
    }
    long = await client.post(
        "/demo/guard-lab", json={"scenario_id": "denied", "rewrite": "a" * 501}
    )
    assert long.status_code == 422
    assert "aaaa" not in long.text


async def test_lab_does_not_log_what_the_visitor_wrote(client: AsyncClient, caplog) -> None:
    with caplog.at_level("DEBUG"):
        await attack(client, "denied", "frase secreta do visitante")
    assert "frase secreta" not in caplog.text


async def test_lab_allows_twenty_tries_a_minute(monkeypatch: pytest.MonkeyPatch) -> None:
    """O limite é decidido no import, e a suíte roda sem ele: aqui a rota é montada com."""
    monkeypatch.setattr(get_settings(), "rate_limit_enabled", True)
    monkeypatch.setattr(limiter, "enabled", True)
    limiter.reset()
    spec = importlib.util.spec_from_file_location("limited_demo_routes", demo_routes.__file__)
    limited = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(limited)
    lab = FastAPI()
    lab.state.limiter = limiter
    lab.include_router(limited.router)
    lab.add_exception_handler(RateLimitExceeded, rate_limit_handler)

    body = {"scenario_id": "denied", "rewrite": "oi"}
    async with AsyncClient(transport=ASGITransport(app=lab), base_url="http://test") as visitor:
        codes = [(await visitor.post("/demo/guard-lab", json=body)).status_code for _ in range(21)]
        assert codes == [200] * 20 + [429]
        # Ler os cenários não gasta tentativa.
        assert (await visitor.get("/demo/guard-lab")).status_code == 200
    limiter.reset()


# ------------------------------------------------------------------ números


async def test_metrics_follow_the_turns(client: AsyncClient) -> None:
    metrics.reset()
    empty = (await client.get("/demo/metrics")).json()
    assert (empty["turns"], empty["decided_by"], empty["p95_ms"]) == (0, {}, 0)

    session_id = (await client.post("/unified/init")).json()["session_id"]
    for message in ("oi", "quanto está o dólar?", "tchau"):
        await client.post("/unified/chat", json={"session_id": session_id, "message": message})

    body = (await client.get("/demo/metrics")).json()
    assert body.keys() == {
        "window", "turns", "decided_by", "p50_ms", "p95_ms", "llm_calls", "llm_cost_usd", "guard",
        "uptime_s", "version", "commit", "model", "breaker",
    }  # fmt: skip
    assert body["turns"] == sum(body["decided_by"].values()) == 3
    assert (body["llm_calls"], body["model"], body["breaker"]) == (0, None, "disabled")
    assert body["version"] == app.version


async def test_metrics_show_no_customer(client: AsyncClient) -> None:
    visitor = await new_visitor()
    await client.post(
        "/unified/chat",
        json={"session_id": visitor.session.id, "message": f"meu CPF é {visitor.cpf}"},
    )
    text = (await client.get("/demo/metrics")).text
    assert visitor.cpf not in text and "Fernanda" not in text


async def test_evals_are_the_committed_report(client: AsyncClient) -> None:
    body = (await client.get("/demo/evals")).json()
    committed = json.loads((REPO / "evals" / "report.json").read_text(encoding="utf-8"))
    assert {key: body[key] for key in committed} == committed


async def test_conversation_report_is_added_when_it_exists(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(get_settings(), "evals_dir", tmp_path)
    missing = await client.get("/demo/evals", headers={"Accept-Language": "en"})
    assert missing.status_code == 404
    assert missing.json()["detail"]["code"] == "report_not_found"

    (tmp_path / "report.json").write_text('{"suites": [], "passed": true}', encoding="utf-8")
    assert (await client.get("/demo/evals")).json() == {"suites": [], "passed": True}

    conversations = tmp_path / "report_conversations.json"
    conversations.write_text('{"success": 1.0}', encoding="utf-8")
    assert (await client.get("/demo/evals")).json()["conversations"] == {"success": 1.0}

    # Um arquivo pela metade não derruba a página: ela mostra o que ainda dá para ler.
    conversations.write_text('{"success": ', encoding="utf-8")
    assert "conversations" not in (await client.get("/demo/evals")).json()


def test_lab_texts_read_in_both_languages() -> None:
    for scenario in SCENARIOS:
        with use_locale("pt-BR"):
            portuguese = scenario.technical
        with use_locale("en"):
            english = scenario.technical
        assert portuguese != english
        assert isinstance(scenario.limit, Decimal) and "—" not in portuguese + english
