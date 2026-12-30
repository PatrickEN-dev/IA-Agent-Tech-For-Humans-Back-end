"""Documento que aponta para o que não existe mais é pior do que documento nenhum.

Os ADRs, o modelo de ameaças e o runbook citam arquivos e testes como prova. Se um deles mudar de
nome, isto falha e alguém relê a frase que se apoiava nele.
"""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PROOF = [*sorted((ROOT / "docs/adr").glob("*.md")), ROOT / "docs/THREAT-MODEL.md", ROOT / "docs/RUNBOOK.md"]
ALL = [*sorted(ROOT.glob("README*.md")), *sorted((ROOT / "docs").rglob("*.md"))]

_LINK = re.compile(r"\]\(([^)\s]+)\)")
_TEST = re.compile(r"`(test_\w+)`")


def _name(path: Path) -> str:
    return path.relative_to(ROOT).as_posix()


@pytest.fixture(scope="module")
def existing_tests() -> set[str]:
    sources = (path.read_text(encoding="utf-8") for path in (ROOT / "tests").glob("test_*.py"))
    return {name for source in sources for name in re.findall(r"def (test_\w+)", source)}


@pytest.mark.parametrize("path", ALL, ids=_name)
def test_every_linked_file_exists(path: Path) -> None:
    links = _LINK.findall(path.read_text(encoding="utf-8"))
    local = [link.split("#")[0] for link in links if not re.match(r"[a-z]+:|#", link)]
    assert [link for link in local if not (path.parent / link).exists()] == []


@pytest.mark.parametrize("path", PROOF, ids=_name)
def test_every_named_test_exists(path: Path, existing_tests: set[str]) -> None:
    named = set(_TEST.findall(path.read_text(encoding="utf-8")))
    assert named - existing_tests == set()


def test_every_threat_names_its_proof() -> None:
    text = (ROOT / "docs/THREAT-MODEL.md").read_text(encoding="utf-8")
    rows = [line for line in text.splitlines() if line.startswith("|")]
    threats = [row for row in rows if not row.startswith(("| Threat", "|---"))]
    assert len(threats) > 20
    for row in threats:
        _, _threat, control, proof, remaining, _ = re.split(r"(?<!\\)\|", row)
        assert "test_" in proof, row
        assert control.strip(), row
        assert remaining.strip(), row


def test_the_runbook_names_only_real_settings() -> None:
    from src.config import Settings

    text = (ROOT / "docs/RUNBOOK.md").read_text(encoding="utf-8")
    named = {name.lower() for name in re.findall(r"`([A-Z][A-Z_]{4,})(?:=[^`]*)?`", text)}
    assert named - set(Settings.model_fields) - {"next_public_", "retired_models"} == set()
