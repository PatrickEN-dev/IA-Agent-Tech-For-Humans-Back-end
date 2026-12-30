# 0005. No agent framework and no swarm

**Status:** accepted, 2026-12-30.

## Context

The original challenge asked for four agents: triage, credit, interview and exchange. An agent
framework is the usual answer: each agent is a prompt with tools, and a model decides who speaks next.

## Decision

The four agents are plain Python classes in [`src/agents`](../../src/agents). A state machine decides
which one answers. The model is not in charge of any step: it can name an intent or write an opening
line, and it has no tools to call.

LangChain is used for one thing, the client of each provider, inside
[`src/llm/providers.py`](../../src/llm/providers.py). `test_so_os_adaptadores_importam_um_sdk_de_modelo`
in [`tests/test_llm_architecture.py`](../../tests/test_llm_architecture.py) fails if any other file
imports a model SDK.

## Rejected: LangGraph, or a swarm of prompts

It would make handoffs between agents easy to write and hard to predict. Here the possible steps are
few and known, and a wrong step can change a credit limit. A state machine can be tested step by step, costs nothing
to run, and cannot be talked into another path by the customer.

## Consequences

- Prompt injection has little to reach. There is no tool for a hijacked model to misuse.
- Every new flow is code, with states and tests. That is slower to write than a prompt.
- The `langchain` package itself was removed from
  [`requirements.txt`](../../requirements.txt): nothing imported it, and it brought LangGraph with it.
