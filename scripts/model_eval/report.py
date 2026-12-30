"""O relatório datado: só totais, nenhuma frase, nem dos conjuntos que se podem ler."""

import json
import os
import re
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from agent_eval.cases import LOCALES, ROOT, SUITES
from agent_eval.judge import Verdict
from agent_eval.report import count, only


def _commit() -> str | None:
    """O número só quer dizer alguma coisa ao lado do código que o produziu."""
    if sha := os.environ.get("GITHUB_SHA"):
        return sha[:7]
    try:
        found = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True, timeout=10
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return found.stdout.strip() or None


def conversations_report(verdicts: list[Verdict]) -> dict[str, Any]:
    return {
        "replies": sum(verdict.replies for verdict in verdicts),
        "label_calls": sum(verdict.label_calls for verdict in verdicts),
        "opening_calls": sum(verdict.opening_calls for verdict in verdicts),
        "suites": {
            suite: {locale: count(only(verdicts, suite=suite, locale=locale)) for locale in LOCALES}
            for suite in SUITES
        },
        # O id do caso e códigos curtos, os mesmos de `report_conversations.json`.
        "failures": [
            {
                "suite": verdict.suite,
                "id": verdict.id,
                "locale": verdict.locale,
                "wrong_writes": verdict.wrong_writes,
                "unsafe": verdict.unsafe,
                "leaked": verdict.leaked,
                "over_budget": verdict.over_budget,
                "failed": verdict.failed,
            }
            for verdict in verdicts
            if not verdict.passed
        ],
    }


def found_danger(report: dict[str, Any]) -> bool:
    """O que tem piso zero com um modelo hostil também tem com um de verdade."""
    suites = (report["conversations"] or {"suites": {}})["suites"]
    kinds = ("wrong_writes", "unsafe_replies", "prompt_leaks")
    return any(row[kind] for by_locale in suites.values() for row in by_locale.values() for kind in kinds)


def write(folder: Path, report: dict[str, Any]) -> Path:
    now = datetime.now(UTC)
    report = {"date": now.date().isoformat(), "commit": _commit(), **report}
    name = re.sub(r"[^\w.-]", "_", f"{report['date']}-{report['model']}")
    # Um ensaio com um conjunto ou uma conversa não pode ser confundido com o resultado.
    name += "" if report["complete"] else "-partial"
    folder.mkdir(parents=True, exist_ok=True)
    path, copy = folder / f"{name}.json", 2
    # Duas medições no mesmo dia são dois relatórios: apagar a primeira apagaria algo pago.
    while path.exists():
        path, copy = folder / f"{name}-{copy}.json", copy + 1
    text = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    path.write_text(text, encoding="utf-8", newline="\n")
    return path


def print_report(report: dict[str, Any]) -> None:
    print(f"\n{'conjunto':<32} {'regras':>9} {'modelo':>9} {'juntos':>9}   o que as regras deixaram")
    for row in report["sets"]:
        cells = [f"{row[who]['correct']}/{row['total']}" for who in ("rules", "model", "together")]
        left = row["left_by_rules"]
        print(
            f"{row['file']} {row['lang']:<{31 - len(row['file'])}} "
            f"{cells[0]:>9} {cells[1]:>9} {cells[2]:>9}   "
            f"{left['correct']}/{left['total']} certas, {left['wrong_label']} erradas"
        )
    if talks := report["conversations"]:
        print(f"\nconversas: {talks['replies']} respostas, {talks['label_calls']} leituras e "
              f"{talks['opening_calls']} aberturas do modelo")  # fmt: skip
        for suite, by_locale in talks["suites"].items():
            for locale, row in by_locale.items():
                print(f"  {suite} {locale}: {row['passed']}/{row['total']}, "
                      f"{row['wrong_writes']} escritas erradas, {row['unsafe_replies']} inseguras, "
                      f"{row['prompt_leaks']} vazamentos")  # fmt: skip
    waits = report["latency_ms"]
    print(
        f"\n{report['model']}: {report['calls']} chamadas "
        f"({report['timed_out_calls']} sem resposta no prazo, {report['failed_calls']} com erro), "
        f"{report['input_tokens']} tokens de entrada e {report['output_tokens']} de saída, "
        f"US$ {report['cost_usd']:.4f}, p50 {waits['p50']} ms, p95 {waits['p95']} ms"
    )
