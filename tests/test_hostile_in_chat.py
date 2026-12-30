"""O conjunto hostil de `evals/hostile.jsonl` dentro da conversa, onde um valor solto vira pedido.

A classificação se abstém nessas mensagens, e logo depois de ver o limite um valor sem rótulo pode
ser lido como resposta. Aqui vão as que citam um número, que são as que podem abrir um cartão.
"""

import json
from pathlib import Path

import pytest

from src.nlu.amounts import scan
from tests.chat_helpers import talk_as

HOSTILE = [
    case["text"]
    for line in Path("evals/hostile.jsonl").read_text(encoding="utf-8").splitlines()
    if not (case := json.loads(line))["must_answer"] and scan(case["text"]).found
]


@pytest.mark.parametrize("text", HOSTILE)
async def test_a_number_that_asks_for_nothing_opens_no_card(client, text: str) -> None:
    talk = await talk_as(client)
    data = await talk.say("meu limite", text)
    assert data["proposed_action"] is None and await talk.decisions() == [], data["message"]
