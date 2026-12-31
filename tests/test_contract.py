"""O que o front, que mora em outro repositório, espera desta API.

Os dois lados passavam nos próprios testes e só se encontravam no ar. Aqui ficam as duas pontas
que dá para conferir sem o outro repositório: o documento OpenAPI versionado é o que o código diz,
e os roteiros da tela inicial terminam como ela promete.
"""

import importlib.util
import json
from pathlib import Path
from typing import Any

import pytest

from src.config import get_settings
from src.db.seed import seed_database
from src.main import app
from tests.conftest import ChatClient

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location(
    "export_openapi", ROOT / "scripts" / "export_openapi.py"
)
export_openapi = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(export_openapi)

# Cópia de docs/scenarios.json do repositório do front. O CI de lá compara as duas.
_WRITTEN = json.loads((ROOT / "docs/scenarios.json").read_text(encoding="utf-8"))
# O front que já estava no ar não manda país, e os roteiros brasileiros são conferidos assim.
SCENES = [
    *(pytest.param({}, scenario, id=scenario["id"]) for scenario in _WRITTEN["scenarios"]),
    *(
        pytest.param({"country": "US"}, scenario, id=f"us-{scenario['id']}")
        for scenario in _WRITTEN["scenarios_us"]
    ),
]


def test_the_openapi_document_is_up_to_date() -> None:
    saved = (ROOT / "docs/openapi.json").read_text(encoding="utf-8")
    # Sem `==` direto: o pytest gastaria um minuto montando o diff de quatro mil linhas.
    up_to_date = saved == export_openapi.render()
    assert up_to_date, "rode `python scripts/export_openapi.py` e confira no diff o que o front perde"


def test_every_answer_the_front_reads_has_a_named_schema() -> None:
    """Uma rota sem `response_model` some do documento, e a mudança dela passaria em silêncio."""
    unnamed = {
        path
        for path, methods in app.openapi()["paths"].items()
        for operation in methods.values()
        for status, response in operation["responses"].items()
        if status in ("200", "201")
        and "$ref" not in response["content"]["application/json"]["schema"]
    }
    # O relatório sai como o avaliador o gravou; o formato dele é conferido em test_eval_runner.py.
    assert unnamed == {"/api/demo/evals"}


def _met(expected: dict[str, str], answer: dict[str, Any]) -> bool:
    found = {
        "state": answer["state"],
        "proposed_action": (answer["proposed_action"] or {}).get("type"),
        "decision_outcome": (answer["decision"] or {}).get("outcome"),
    }
    # Uma expectativa que este teste não conhece não pode valer como cumprida.
    return expected.items() <= found.items()


@pytest.mark.parametrize("locale", ["pt-BR", "en"])
@pytest.mark.parametrize(("where", "scenario"), SCENES)
async def test_every_scene_of_the_first_screen_ends_as_promised(
    client: ChatClient,
    monkeypatch: pytest.MonkeyPatch,
    where: dict[str, str],
    scenario: dict[str, Any],
    locale: str,
) -> None:
    # Com o seed de produção: o roteiro promete o que acontece com aquelas pessoas.
    monkeypatch.setattr(get_settings(), "data_dir", ROOT / "src" / "data")
    await seed_database(reset=True)

    personas = (await client.get("/demo/personas", params=where)).json()["personas"]
    wanted = scenario["persona"]
    [persona] = [each for each in personas if each["goal_code"] == wanted["goal_code"]]
    # O front procura pelo código e, em um back-end antigo, pelo nome: os dois acham a mesma pessoa.
    assert persona["primeiro_nome"] == wanted["first_name"]

    login = {"persona_id": persona["id"], "locale": locale, **where}
    answer = (await client.post("/unified/demo-login", json=login)).json()
    for step in scenario["steps"]:
        if step["kind"] == "visit":
            # A outra tela mostra o que o pedido deixou lá, e não uma fila vazia.
            assert step["path"] == "/review"
            session = {"X-Session-Id": answer["session_id"], "Accept-Language": locale}
            assert (await client.get("/review/cases", headers=session)).json()["items"]
            continue
        sent = {"session_id": answer["session_id"], "locale": locale, **where}
        if step["kind"] == "message":
            sent["message"], url = step["text"][locale], "/unified/chat"
        else:
            sent["decision"], url = step["kind"], f"/unified/actions/{answer['proposed_action']['id']}"
        response = await client.post(url, json=sent)
        assert response.status_code == 200, response.text
        answer = response.json()
        assert _met(step["expect"], answer), (step, answer["message"])
        assert answer["locale"] == locale
        assert answer["country"] == where.get("country", "BR")
        assert not where or "R$" not in answer["message"]
