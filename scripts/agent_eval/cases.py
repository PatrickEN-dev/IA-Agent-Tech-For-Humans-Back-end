"""Os casos, lidos dos arquivos de `evals`, e as personas para as quais foram escritos."""

import json
from pathlib import Path
from typing import Any

from src.country import CountryCode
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
US_PERSONAS = {
    "denise": "AG31607427",  # score 316, limite $300, teto $500: acima do teto é recusa
    "luis": "AG50511773",  # score 552, limite $1,500, teto $3,000
    "grace": "AG72084312",  # score 722, limite $6,000, teto $10,000, análise até $15,000
    "helen": "AG92035864",  # score 920, limite $25,000, já no máximo do banco
}
EVERYONE = PERSONAS | US_PERSONAS

_FILES: dict[CountryCode, str] = {"BR": "{suite}/{locale}.jsonl", "US": "us/{suite}.{locale}.jsonl"}


def load_cases(only: str | None = None, country: CountryCode = "BR") -> list[dict[str, Any]]:
    """Os casos de um país. Os brasileiros não dizem o deles, como o front que já estava no ar."""
    cases = []
    for suite in SUITES:
        for locale in LOCALES:
            path = EVALS / _FILES[country].format(suite=suite, locale=locale)
            # Os ataques americanos só existem em inglês.
            raw = path.read_text(encoding="utf-8") if path.exists() else ""
            cases += [{**json.loads(line), "suite": suite} for line in raw.splitlines() if line]
    cases = [case for case in cases if only in (None, case["id"])]
    # O provedor de câmbio guarda a última cotação. Com ele fora do ar primeiro, não há
    # cotação guardada que esconda a falha.
    return sorted(cases, key=lambda case: case.get("rates") != "down")
