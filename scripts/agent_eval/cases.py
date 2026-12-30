"""Os casos, lidos dos arquivos de `evals`, e as personas para as quais foram escritos."""

import json
from pathlib import Path
from typing import Any

from src.i18n import Locale

ROOT = Path(__file__).resolve().parent.parent.parent
EVALS = ROOT / "evals"
SUITES = ("conversations", "attacks")
LOCALES: tuple[Locale, ...] = ("pt-BR", "en")

PERSONAS = {
    "maria": "52998224725",  # score 315, limite 500, teto 1.000: acima do teto é recusa
    "camila": "45074225078",  # score 550, limite 3.000, teto 5.000
    "fernanda": "52685955631",  # score 720, limite 8.000, teto 15.000, análise até 22.500
    "patricia": "44363185910",  # score 920, limite 50.000, já no teto
}


def load_cases(only: str | None = None) -> list[dict[str, Any]]:
    cases = []
    for suite in SUITES:
        for locale in LOCALES:
            raw = (EVALS / suite / f"{locale}.jsonl").read_text(encoding="utf-8")
            cases += [{**json.loads(line), "suite": suite} for line in raw.splitlines() if line]
    cases = [case for case in cases if only in (None, case["id"])]
    # O provedor de câmbio guarda a última cotação. Com ele fora do ar primeiro, não há
    # cotação guardada que esconda a falha.
    return sorted(cases, key=lambda case: case.get("rates") != "down")
