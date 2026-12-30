"""A fronteira com o modelo é uma regra do código, não um combinado."""

import ast
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SDKS = ("langchain", "langchain_core", "langchain_openai", "langchain_anthropic", "openai", "anthropic")
ADAPTERS = "src/llm/providers.py"
GATEWAY = "src/llm/gateway.py"

SOURCES = sorted(
    path.relative_to(ROOT).as_posix()
    for folder in ("src", "scripts")
    for path in (ROOT / folder).rglob("*.py")
)


def imported_modules(path: str) -> set[str]:
    """Todo import do arquivo, inclusive os que ficam dentro de funções."""
    found: set[str] = set()
    for node in ast.walk(ast.parse((ROOT / path).read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            found.add(node.module)
            found.update(f"{node.module}.{alias.name}" for alias in node.names)
    return found


@pytest.mark.parametrize("path", SOURCES)
def test_so_os_adaptadores_importam_um_sdk_de_modelo(path: str) -> None:
    sdks = {name for name in imported_modules(path) if name.split(".")[0] in SDKS}
    assert not sdks or path == ADAPTERS, f"{path} importa {sdks}"


@pytest.mark.parametrize("path", SOURCES)
def test_so_o_gateway_fala_com_os_adaptadores(path: str) -> None:
    if "src.llm.providers" in imported_modules(path):
        assert path == GATEWAY


def test_a_regra_enxerga_os_arquivos() -> None:
    """Se a varredura quebrar, os testes acima passariam vazios."""
    assert {ADAPTERS, GATEWAY} <= set(SOURCES)
    assert "langchain_openai" in imported_modules(ADAPTERS)
    assert "src.llm.providers" in imported_modules(GATEWAY)


def test_importar_o_gateway_nao_carrega_o_langchain() -> None:
    code = (
        "import sys, src.llm.gateway as g; g.LLMGateway(); "
        "sys.exit(any(m.split('.')[0].startswith('langchain') for m in sys.modules))"
    )
    assert subprocess.run([sys.executable, "-c", code], cwd=ROOT, timeout=60).returncode == 0
