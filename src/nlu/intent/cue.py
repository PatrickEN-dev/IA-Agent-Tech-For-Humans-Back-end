"""O que é uma pista: um padrão que aponta uma intenção, com um peso.

As listas estão em `cues_pt` e `cues_en`, e quem as aplica à mensagem é `scoring`. O peso:

- 1: só nomeia o assunto ("limite"). Decide sozinho em pouquíssimos casos;
- 2 e 3: verbo com objeto ("aumentar ... limite");
- 4 e 5: uma construção que só tem um sentido ("cancela o aumento", "não preciso de tanto limite");
- 6: segurança, que ganha até no empate (o desempate está em `evidence`).
"""

import re
from dataclasses import dataclass
from typing import Literal

# A mensagem pergunta ou conta?
Mood = Literal["asks", "tells"]


@dataclass(frozen=True)
class Cue:
    intent: str
    weight: int
    pattern: re.Pattern[str]
    # Algumas frases só têm um sentido: "meu limite é baixo demais" reclama, e com "?" pergunta;
    # "650 é um bom score?" pergunta, e sem "?" conta. A pista fica muda no outro caso.
    when: Mood | None = None
    # Pede uma ação sem o verbo do pedido ("quero mais folga no cartão"). É fácil dizer o mesmo
    # recusando ou perguntando, então qualquer negação ou pergunta em volta cala a pista.
    strict: bool = False
    # Não nomeia o limite ("sobe para 6 mil"): antes do verbo só cabe quem pede. Em "o aluguel vai
    # subir para 1800" quem sobe é o aluguel.
    nameless: bool = False


def cue(
    intent: str,
    weight: int,
    *parts: str,
    gap: int = 3,
    when: Mood | None = None,
    strict: bool = False,
    nameless: bool = False,
) -> Cue:
    """Partes na ordem, com até `gap` palavras quaisquer entre elas."""
    between = rf"(?: \w+){{0,{gap}}} "
    body = between.join(f"({part})" for part in parts)
    return Cue(intent, weight, re.compile(rf"(?<!\w){body}(?!\w)"), when, strict, nameless)
