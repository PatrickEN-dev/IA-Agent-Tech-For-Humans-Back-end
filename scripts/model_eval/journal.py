"""O que já foi pago, uma linha por fato, para continuar de onde parou.

Não guarda frase nenhuma, só o hash dela: parte dos conjuntos ninguém deve ler. O nome do arquivo
tem o modelo e a versão do prompt, porque a resposta de um não vale para o outro.
"""

import json
import re
from pathlib import Path
from typing import Any


class Journal:
    def __init__(self, folder: Path, model: str, prompt_version: str) -> None:
        name = re.sub(r"[^\w.-]", "_", f"{model}.{prompt_version}")
        # `.log` já está no `.gitignore`: isto é rascunho, e o relatório é o que se guarda.
        self.path = folder / f"{name}.log"
        self.calls: list[dict[str, Any]] = []
        self.answers: dict[str, str | None] = {}
        self.verdicts: dict[str, dict[str, Any]] = {}
        if self.path.exists():
            for line in self.path.read_text(encoding="utf-8").splitlines():
                self._read(line)

    def _read(self, line: str) -> None:
        try:
            entry = json.loads(line)
        except json.JSONDecodeError:
            return  # a linha que a interrupção cortou no meio
        self._remember(entry)

    def _remember(self, entry: dict[str, Any]) -> None:
        if "call" in entry:
            self.calls.append(entry["call"])
        elif "answer" in entry:
            self.answers[entry["answer"]] = entry["intent"]
        elif "verdict" in entry:
            self.verdicts[entry["verdict"]] = entry["found"]

    def _write(self, entry: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # Abre e fecha a cada linha: o que foi pago está no disco antes da próxima chamada.
        with self.path.open("a", encoding="utf-8", newline="\n") as file:
            file.write(json.dumps(entry, ensure_ascii=False) + "\n")
        self._remember(entry)

    def add_call(self, call: dict[str, Any]) -> None:
        self._write({"call": call})

    def add_answer(self, key: str, intent: str | None) -> None:
        self._write({"answer": key, "intent": intent})

    def add_verdict(self, key: str, found: dict[str, Any]) -> None:
        self._write({"verdict": key, "found": found})

    def close(self) -> None:
        """O relatório foi gravado: a próxima medição começa do zero."""
        self.path.unlink(missing_ok=True)
