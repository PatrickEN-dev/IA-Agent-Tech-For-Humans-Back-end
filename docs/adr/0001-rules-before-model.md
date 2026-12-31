# 0001. Rules before the model

**Status:** accepted, 2026-12-30.

## Context

Most messages to a bank assistant are short and repetitive. The demo also has to work with no API
key, on a free server, in Portuguese and English. And a wrong intent is not equal to a wrong word:
it opens the wrong flow.

## Decision

Keyword rules in [`src/nlu/rules.py`](../../src/nlu/rules.py) read every message first. They return
an intent and the words that decided it, or they abstain. Only then may
[`src/llm/gateway.py`](../../src/llm/gateway.py) ask a model, and the model can only pick a label
from a closed list. An answer outside the list, or below the confidence cut, counts as an abstention
(`test_saida_fora_do_esquema_e_abstencao` in
[`tests/test_llm_gateway.py`](../../tests/test_llm_gateway.py)).

## Rejected: the model classifies everything

It would understand more phrasings. It would also add a network call and a cost to every turn, stop
working without a key, and give no reason for a choice. Rules are easy to test and easy to explain in
the trace.

## Consequences

- With the model off, the assistant keeps working. `/health/ready` then reports `rules_only`, and
  that is a normal mode, not a fault (`test_ready_describes_what_is_running` in
  [`tests/test_probes.py`](../../tests/test_probes.py)).
- Rules generalize badly. They get 92.8% (297 of 320) on the half of a pool that was read to write them,
  and 71.6% (229 of 320) on the half that nobody read ([`evals/report.json`](../../evals/report.json)).
  The second number is the one to trust.
- They would rather abstain than guess: on the unread half they give no answer to 23.1% of the sentences
  and a wrong one to 5.3%.
- A new word can break an old sentence, so CI runs every set against its floor
  ([`scripts/eval_intents.py`](../../scripts/eval_intents.py)), and
  `test_the_published_report_matches_the_code` in
  [`tests/test_eval_runner.py`](../../tests/test_eval_runner.py) fails when the report is stale.
