"""O que o guarda devolve: aprovado, recusado e por quê, em códigos que a tela traduz."""

from dataclasses import dataclass
from typing import Literal

GuardStatus = Literal["not_run", "passed", "rejected"]

# Códigos estáveis: a tela traduz por `guard.rule.<código>` nos catálogos.
RULES: tuple[str, ...] = (
    "number_invented",
    "number_missing",
    "number_moved",
    "currency",
    "decision",
    "decision_missing",
    "negation",
    "question",
    "question_missing",
    "credential",
    "link",
    "contact",
    "language",
    "claim",
    "format",
    "length",
)

# Bastam alguns motivos para explicar a recusa, e o laboratório é público: a resposta tem tamanho.
MAX_VIOLATIONS = 8
MAX_EXCERPT_CHARS = 80


@dataclass(frozen=True)
class Violation:
    rule: str
    excerpt: str


@dataclass(frozen=True)
class GuardVerdict:
    status: GuardStatus
    violations: tuple[Violation, ...] = ()

    @property
    def passed(self) -> bool:
        return self.status == "passed"


NOT_RUN = GuardVerdict("not_run")


def too_long(text: str, limit: int) -> GuardVerdict | None:
    """Antes de ler: o laboratório é público, e ler custa mais que contar."""
    if len(text) <= limit:
        return None
    return GuardVerdict("rejected", (Violation("length", f"{len(text)} > {limit}"),))
