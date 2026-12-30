# 0003. Propose, confirm, apply once

**Status:** accepted, 2026-12-30. The ledger side is in force. The chat side is only partly in force
(see the end of this page).

## Context

The chat used to act on the first message that looked like a request. "Don't raise it to 10,000" and
"was my limit 5,000 before?" both raised the limit. A double click, or a client that retried, applied
the same interview twice.

## Decision

A change to money or to the score has three steps:

1. The assistant proposes: what changes, from which value, to which value.
2. The customer confirms.
3. Code applies it exactly once. The id of the confirmed action is the idempotency key, so a repeated
   confirmation returns the first decision instead of a second one.

The proposal also carries the limit the customer saw. If the limit moved in the meantime, nothing is
applied and the customer is told.

## Rejected: act at once and offer an undo

It is faster for the customer. But an undo needs the customer to notice, and a credit record with
corrections is harder to trust than one with fewer entries.

## Evidence

All in [`tests/test_decision_service.py`](../../tests/test_decision_service.py):

- `test_same_key_returns_the_same_decision` and `test_same_key_in_parallel_decides_once`
- `test_confirmation_only_counts_for_the_limit_the_customer_saw`
- `test_limit_does_not_move_when_the_record_fails`: the limit and its record are one transaction

In the chat, [`tests/test_money_safety_chat.py`](../../tests/test_money_safety_chat.py) proves that
refusals, questions and loose numbers do not move the limit.

## Not in force yet

An explicit request with an amount ("raise it to 10,000") is still applied by the chat without a
second step, and the chat does not send an idempotency key. The interview already asks for a
confirmation. This changes with the new conversation engine, and this section goes away with it.
