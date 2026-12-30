"""Escreve o contrato HTTP em docs/openapi.json.

Uso:
    python scripts/export_openapi.py

O front mora em outro repositório e não vê os nossos schemas. Com o documento versionado, uma
mudança de campo aparece no diff do PR, e não na tela de quem visita. `tests/test_contract.py`
falha se o arquivo não for o que o código diz hoje.
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.main import app  # noqa: E402

DOCUMENT = ROOT / "docs" / "openapi.json"


def render() -> str:
    return json.dumps(app.openapi(), ensure_ascii=False, indent=2) + "\n"


if __name__ == "__main__":
    DOCUMENT.write_text(render(), encoding="utf-8", newline="\n")
    print(f"{DOCUMENT.relative_to(ROOT).as_posix()} atualizado")
