# 0002. The model writes an opening line only

**Status:** accepted, 2026-12-30.

## Context

The first version sent the finished answer to the model and asked for a warmer text. A guard then
checked that every number had survived. Reviewers broke it without touching a number: a rewrite could
say "approved" above a denial, add a phone number, or drop the question at the end.

## Decision

The model may write one short sentence that goes in front of the answer. The answer itself is
appended by code, letter for letter (`test_fatos_saem_letra_por_letra` in
[`tests/test_llm_gateway.py`](../../tests/test_llm_gateway.py)). The sentence is thrown away unless
every word is in a short list of courtesy words, in the customer's language. That leaves no room for a
number, a currency, a link, a contact, a decision or a request for a secret. The rules are in [`src/llm/guard.py`](../../src/llm/guard.py) and are plain code, not
another prompt.

Answers with an amount, a decision or sign-in data never go to the model at all
(`test_valor_decisao_e_cadastro_nao_vao_ao_modelo`, same file).

## Rejected: rewrite the whole answer and check it afterwards

It reads better. But the guard would have to prove that two texts mean the same, and reviewers kept
finding ways around it. With an opening line, the guard only has to prove that a sentence says
nothing.

## Consequences

- A hijacked model can waste a sentence. It cannot change a fact
  (`test_cliente_recebe_so_o_texto_do_codigo` in
  [`tests/test_llm_in_chat.py`](../../tests/test_llm_in_chat.py)).
- Most answers sound like templates, because they are. That is the price.
- Known attacks are kept as test cases in
  [`tests/test_llm_guard.py`](../../tests/test_llm_guard.py). A new one becomes a new line there.
