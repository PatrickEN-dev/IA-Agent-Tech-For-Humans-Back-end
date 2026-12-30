"""Os arquivos de operação dizem a verdade sobre o código.

Uma variável com nome errado no `render.yaml` não dá erro em lugar nenhum: a configuração só não
vale. Foi assim que a produção rodou meses com um endereço de câmbio que ninguém lia.
"""

import re
from pathlib import Path

import pytest
import yaml

from src.config import Settings

ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS = sorted((ROOT / ".github/workflows").glob("*.yml"))


def _env_example() -> dict[str, str]:
    lines = (ROOT / ".env.example").read_text(encoding="utf-8").splitlines()
    return dict(line.split("=", 1) for line in lines if line and not line.startswith("#"))


def _render_service() -> dict:
    return yaml.safe_load((ROOT / "render.yaml").read_text(encoding="utf-8"))["services"][0]


def _render_env() -> dict[str, str | None]:
    return {item["key"]: item.get("value") for item in _render_service()["envVars"]}


@pytest.fixture
def _clean_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in Settings.model_fields:
        monkeypatch.delenv(name.upper(), raising=False)


class TestSettings:
    @pytest.mark.parametrize("variables", [_env_example(), _render_env()], ids=["env", "render"])
    def test_every_variable_is_read_by_the_code(self, variables: dict) -> None:
        assert {name.lower() for name in variables} <= set(Settings.model_fields)

    def test_the_example_boots_as_a_demo(self, _clean_environment: None) -> None:
        settings = Settings(_env_file=ROOT / ".env.example")
        assert settings.demo_mode
        assert settings.jwt_secret_was_drawn
        assert not settings.has_model()
        assert settings.cors_origin_list() == []

    @pytest.mark.parametrize(
        ("variables", "on"),
        [
            ({"USE_LANGCHAIN": "true"}, True),
            ({"LLM_ENABLED": "true"}, True),
            ({"LLM_ENABLED": "false", "USE_LANGCHAIN": "true"}, False),
            ({"LLM_ENABLED": "true", "USE_LANGCHAIN": "false"}, True),
            ({}, False),
        ],
    )
    def test_the_old_name_of_the_model_switch_still_works(
        self, _clean_environment: None, monkeypatch: pytest.MonkeyPatch, variables: dict, on: bool
    ) -> None:
        """A implantação usa o nome antigo. Sem ele, o modelo se desligaria em silêncio."""
        monkeypatch.delenv("USE_LANGCHAIN", raising=False)
        for name, value in variables.items():
            monkeypatch.setenv(name, value)
        assert Settings(_env_file=None).llm_enabled is on

    def test_the_example_shows_the_defaults(self, _clean_environment: None) -> None:
        """Quem copia o exemplo não pode acabar com um limite diferente do que o código adota."""
        example, default = Settings(_env_file=ROOT / ".env.example"), Settings(_env_file=None)
        # O que a demonstração liga de propósito, e o segredo, que é sorteado.
        different = {"llm_enabled", "demo_reset_on_start", "jwt_secret_key"}
        optional = {"openai_api_key", "anthropic_api_key", "serpro_api_token"}
        for name in Settings.model_fields.keys() - different - optional:
            assert getattr(example, name) == getattr(default, name), name

    def test_production_values_are_valid(
        self, _clean_environment: None, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        for name, value in _render_env().items():
            if value is not None:
                monkeypatch.setenv(name, value)
        settings = Settings(_env_file=None)
        assert settings.rate_limit_enabled
        assert settings.json_logs
        assert settings.cors_origin_list() == []

    def test_no_secret_has_a_value_in_the_repository(self) -> None:
        secret = re.compile(r"KEY|TOKEN|SECRET")
        for variables in (_env_example(), _render_env()):
            for name, value in variables.items():
                if secret.search(name) and name != "LLM_DAILY_TOKEN_BUDGET":
                    assert not value, name

    def test_render_probes_a_route_that_exists(self) -> None:
        from src.main import app

        assert _render_service()["healthCheckPath"] in app.openapi()["paths"]


class TestImage:
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")

    def test_every_base_is_pinned_by_digest(self) -> None:
        bases = re.findall(r"^FROM (\S+)", self.dockerfile, re.MULTILINE)
        assert len(bases) == 2
        assert all(re.search(r"@sha256:[0-9a-f]{64}$", base) for base in bases)

    def test_the_last_stage_does_not_run_as_root(self) -> None:
        last = self.dockerfile.rsplit("\nFROM ", 1)[1]
        assert re.findall(r"^USER (\S+)", last, re.MULTILINE) == ["app"]
        assert last.index("\nUSER ") < last.index("\nCMD ")

    def test_the_probe_does_not_depend_on_the_database(self) -> None:
        assert "/health/live" in self.dockerfile.split("HEALTHCHECK", 1)[1]

    def test_the_server_adds_no_way_around_the_limits(self) -> None:
        """Os dois são do servidor, e nenhum teste que chama o app direto os veria."""
        command = self.dockerfile.rsplit("\nCMD ", 1)[1]
        # Sem isto o uvicorn troca o endereço da conexão pelo que o X-Forwarded-For disser.
        assert " --no-proxy-headers" in command
        # Um pedido de WebSocket não é "http" para os middlewares, e passaria sem limite nenhum.
        assert " --ws none" in command

    def test_only_listed_files_enter_the_build(self) -> None:
        lines = (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
        rules = [line for line in lines if line and not line.startswith("#")]
        assert rules[0] == "*"
        copied = re.findall(r"^COPY (?!--from)(\S+)", self.dockerfile, re.MULTILINE)
        assert {rule[1:] for rule in rules if rule.startswith("!")} == set(copied)


class TestWorkflows:
    @pytest.mark.parametrize("path", WORKFLOWS, ids=lambda path: path.name)
    def test_actions_are_pinned_and_permissions_minimal(self, path: Path) -> None:
        text = path.read_text(encoding="utf-8")
        for action in re.findall(r"uses: (.+)", text):
            assert re.fullmatch(r"[\w./-]+@[0-9a-f]{40} # v[\d.]+", action), action
        workflow = yaml.safe_load(text)
        assert workflow["permissions"] == {"contents": "read"}
        for name, job in workflow["jobs"].items():
            assert "permissions" not in job, name
            assert job["timeout-minutes"] <= 15, name
            checkouts = [step for step in job["steps"] if "checkout" in step.get("uses", "")]
            assert all(step["with"]["persist-credentials"] is False for step in checkouts)

    def test_no_expression_reaches_a_shell(self) -> None:
        """`${{ }}` dentro de `run` cola no comando o texto de quem abriu o PR."""
        for path in WORKFLOWS:
            for job in yaml.safe_load(path.read_text(encoding="utf-8"))["jobs"].values():
                assert not [s for s in job["steps"] if "${{" in s.get("run", "")], path.name
