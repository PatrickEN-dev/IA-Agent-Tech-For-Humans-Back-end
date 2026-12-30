"""Os relatórios de avaliação que o CI gera e versiona, para a página pública."""

import json
import logging
from pathlib import Path
from typing import Any

from src.utils.exceptions import ReportNotFound

logger = logging.getLogger(__name__)

LANGUAGE_REPORT = "report.json"
CONVERSATION_REPORT = "conversations_report.json"


def read_reports(folder: Path) -> dict[str, Any]:
    """O relatório de linguagem, com o das conversas em `conversations` quando ele existe."""
    language = _read(folder / LANGUAGE_REPORT)
    if language is None:
        raise ReportNotFound()
    conversations = _read(folder / CONVERSATION_REPORT)
    return language if conversations is None else {**language, "conversations": conversations}


def _read(path: Path) -> dict[str, Any] | None:
    """`None` se o arquivo não serve. Uma página de números não vale um erro 500."""
    if not path.is_file():
        return None
    try:
        report = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        logger.exception("Relatorio de avaliacao ilegivel: %s", path.name)
        return None
    return report if isinstance(report, dict) else None
