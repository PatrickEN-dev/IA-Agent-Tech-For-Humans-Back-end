# 0006. No token streaming

**Status:** accepted, 2026-12-30.

## Context

Chat products show text as the model writes it, because the model writes the whole answer and takes
seconds.

## Decision

`POST /api/unified/chat` returns one JSON object with the complete answer.

## Rejected: streaming tokens to the browser

- The guard judges a complete sentence. A streamed one would be on the customer's screen before the
  guard could reject it. In a bank, "approved" that disappears a second later is worse than a wait.
- There is little to stream. The model writes one opening line at most
  ([0002](0002-opening-line-only.md)), and the facts are ready before the model is asked.

## Consequences

- A turn can wait for the model, so the wait has a ceiling. `LLM_TURN_DEADLINE_SECONDS` (4 seconds in
  [`src/config.py`](../../src/config.py)) covers all model calls of one turn, and then the answer goes
  out without the opening (`test_provedor_pendurado_custa_no_maximo_o_prazo_do_turno` in
  [`tests/test_llm_gateway.py`](../../tests/test_llm_gateway.py)).
- After repeated failures a circuit breaker stops asking for a while
  (`test_disjuntor_abre_e_para_de_chamar`, same file).
- The client has to show that something is happening. That is a job for the front end.
