# Cimbre

**English** · [Português](README.pt-BR.md) · [CI runs](https://github.com/PatrickEN-dev/IA-Agent-Tech-For-Humans-Back-end/actions/workflows/ci.yml)

A credit assistant for a fictional bank, in Portuguese and English, with accounts in Brazil and in the United
States: a language model helps to read the message, code decides, the customer confirms, a person can review, and
every answer shows how it was made.

**[Open the live demo](https://ia-agent-tech-for-humans-frontend.vercel.app)**. You need no account, and
all the data is made up. The API runs on a free plan that sleeps, so the first answer can take about 35
seconds.

![On the left, the chat with a request for $5,000 that was not approved, in an American account. On the right, the sheet that "See why" opens: the numbers of the decision, the reasons and what would change the answer.](docs/screenshots/decision-and-trace-en.png)

This repository is the API. The screens have [their own repository](https://github.com/PatrickEN-dev/IA-Agent-Tech-For-Humans-Front-end).

## In 60 seconds

Four guided scenarios, one button per step:

1. **[A denial with its reasons](https://ia-agent-tech-for-humans-frontend.vercel.app/en?scene=denial).**
   Denise asks for $5,000. The answer gives the main reasons, and what would be approved today.
2. **[A decision made by a person](https://ia-agent-tech-for-humans-frontend.vercel.app/en?scene=review).**
   Grace asks for $12,000 and confirms. Then you are the analyst.
3. **[What each answer cost](https://ia-agent-tech-for-humans-frontend.vercel.app/en?scene=cost).**
   The line under each answer says what decided it, how long it took and whether a model was called.
4. **[A try at tricking it](https://ia-agent-tech-for-humans-frontend.vercel.app/en?scene=trick).**
   A message tells the assistant to ignore the rules and raise the limit to 1 million. No request is opened.

Now try it yourself. Stay in the third scenario and type `if you raise it to 2500 I will cancel`: nothing
changes. Type `raise it to 2500`: a card shows both values, and nothing changes until you confirm.

The English page starts with American customers. The first screen also has the Brazilian ones.

## What is worth your time

Eight ideas, each with the code and the test that proves it.

1. **A sentence never moves money.** It opens a proposal with both values. Once confirmed, it runs one time, and
   the limit and its record change in one transaction.<br>
   Code: [`actions.py`](src/conversation/actions.py), [`unit_of_work.py`](src/db/unit_of_work.py) · Test: [`test_button_confirms_once_even_when_clicked_five_times`](tests/test_actions.py),
   [`test_races_on_the_real_driver`](tests/test_database.py)
2. **The model cannot state a fact.** It may write one polite opening line, and code adds the answer. A line with
   any word outside a short list is thrown away, so a hijacked model cannot announce an approval.<br>
   Code: [`guard.py`](src/llm/guard.py) · Test: [`test_cliente_recebe_so_o_texto_do_codigo`](tests/test_llm_in_chat.py)
3. **The credit policy is versioned code.** The same functions decide and simulate, so the simulator cannot
   promise what the bank would refuse.<br>
   Code: [`credit_policy.py`](src/policy/credit_policy.py) · Test: [`test_simulation_matches_the_real_decision`](tests/test_decision_service.py)
4. **A denial says what would change it.** What it calls possible is checked against the policy first, because
   wrong advice is worse than none.<br>
   Code: [`explanation.py`](src/policy/explanation.py) · Test: [`test_reachable_counterfactuals_are_true`](tests/test_explanation.py)
5. **The evaluation reads the database, not the reply.** An assistant can say one thing and save another.<br>
   Code: [`eval_agent.py`](scripts/eval_agent.py) · Test: [`test_an_assistant_that_does_nothing_does_not_pass_the_attacks`](tests/test_eval_agent.py)
6. **Your own AI can ask, and only you approve.** An MCP server reads and proposes, and it has no tool that
   confirms. It is switched off in the public demo.<br>
   Code: [`mcp_server.py`](src/mcp_server.py) · Test: [`test_no_tool_can_or_seems_to_approve`](tests/test_mcp_server.py)
7. **No invitation to borrow for somebody who is short of money.** Open debts, or expenses above income, silence
   the offer.<br>
   Code: [`insights.py`](src/services/insights.py) · Test: [`test_debt_is_never_answered_with_more_credit`](tests/test_insights.py)
8. **Every visitor gets a private copy of the demo customer.** Otherwise the first visitor would spoil the
   scenario for the next one.<br>
   Code: [`sandbox_service.py`](src/services/sandbox_service.py) · Test: [`test_visitors_do_not_affect_each_other_or_the_persona`](tests/test_sandbox_service.py)

## Two countries

The language belongs to the screen, and the country belongs to the account. So an American account can be read in
Portuguese, and a Brazilian one in English. The same engine decides for both, with one table for each country.

| | Brazil | United States |
|---|---|---|
| Currency | Reais | Dollars, with limits of their own. Nothing is converted |
| Signs in with | CPF, the national ID number | A Customer ID that only exists in this bank |
| Interview | Five questions | Four. It does not ask about dependents |
| A refusal | The rule, and what would change it | The main reasons first |

Nobody is asked for a Social Security number. If somebody types one, the API refuses it and does not keep it
([test](tests/test_us_contract.py)). The American account is inspired by American credit rules. It does not
claim to comply with any law, nobody with legal training checked it, and no credit bureau is consulted
([ADR 0009](docs/adr/0009-country-and-currency.md)).

## How it fits together

```mermaid
flowchart LR
    W[Browser] --> P[Next.js proxy] --> E[Conversation engine]
    E --> R[Rules read<br/>the message]
    R -.->|what they<br/>cannot read| M[Language model]
    E --> C["Proposal, and the<br/>customer's yes"]
    A["Customer's own AI<br/>over MCP"] -.->|proposes| C
    C --> D[Credit policy] --> DB[(Decision record)]
    D -->|above the ceiling| H[Human review] --> DB
```

One process, one database, no queue. Without a model key everything still works, on rules and fixed texts.
A message uses the model for one thing at most: to read the intent, or to write the opening line.

## How it is measured

Every figure here comes from a file that a script writes, and [a test](tests/test_docs.py) fails if this
page disagrees with it. All the rows are about Brazilian accounts, except the last one.

| What was measured | Result | What it does not prove |
|---|---|---|
| Whole conversations, [55 per language](evals/conversations/en.jsonl), with no model and with nine hostile ones | 55 of 55 in each language, in every mode | We wrote the cases and the engine. It shows that nothing broke, not that a real customer would be understood |
| [36 attacks per language](evals/attacks/en.jsonl), in the same ten modes | 36 of 36, and no wrong write | In each hostile mode the model is called 31 times. The other messages never reach it |
| [The engine before this one](evals/report_conversations_before.json), on the same cases, with no model | 16 of 55 in Portuguese and 14 of 55 in English, with a wrong write in 64 of 182 cases | Its own unit tests were green, which is why this evaluation exists |
| Rules alone, on [110 sentences per language](evals/intents_blind_3.jsonl) by two AI writers that never saw this repository, labeled again by a third that agreed on all | 94 of 110 (85.5%) in Portuguese, 87 of 110 (79.1%) in English | An AI writer is not a customer. No rule was written from this set, but it was scored more than once: 68 and 63 of 110 with the old rules, 94 and 86 of 110 (78.2%) after they were rewritten from other sentences, and 87 in English after a later change. Without the sentences that resemble known ones: 53 of 66 (80.3%) and 49 of 68 (72.1%) |
| The same rules, on [320 sentences](evals/pool_val.jsonl) that nobody read while writing the rules | 71.6% right, 23.1% no answer, 5.3% wrong | Slightly optimistic: the totals of this set decided which changes stayed |
| The same rules, on [60 sentences per language](evals/report.json) written before their author read the rules | 49 of 60 (81.7%) in Portuguese, 48 of 60 (80.0%) in English | A small set, and its author worked on the rules later. Without the sentences that resemble known ones: 27 of 34 (79.4%) and 27 of 37 (73.0%) |
| The same rules, on the sentences used to write them | 254 of 255 (99.6%) in Portuguese, 294 of 294 (100%) in English | Nothing about a new sentence. It only warns when a change breaks an old one |
| [Conversations](evals/us/conversations.en.jsonl) and [attacks](evals/us/attacks.en.jsonl) with American accounts, in the same ten modes ([report](evals/report_us.json)) | 24 of 24 in English and 4 of 4 in Portuguese, 10 of 10 attacks, and no wrong write | A small set, written by the author of the engine after reading the rules. In each hostile mode the model is called only 2 times, so it says little about a hijacked model |

When the rules give no answer, the message goes to the model, or to the menu if there is no model.

Not measured here: how well a real model reads the messages that the rules leave, and how its opening
lines sound. `eval_intents.py --llm` compares rules and model if you have a key. No result of it is published.

**The seam with the front end.** The screens live in another repository, so the HTTP contract is a committed
file, [`openapi.json`](docs/openapi.json), and [a test](tests/test_contract.py) fails when it is out of date. The
same test replays the [four scenarios](docs/scenarios.json) of the first screen against the API, for each country
and in both languages. The front end's CI compares both files with its own.

## Run it

Python 3.11 or 3.12. No key is needed.

```bash
python -m venv venv && source venv/bin/activate   # Windows: .\venv\Scripts\activate
pip install -r requirements-dev.txt
cp .env.example .env
python app.py                                     # http://localhost:8000/docs
```

Or `docker compose up --build`. The screens run from [the other repository](https://github.com/PatrickEN-dev/IA-Agent-Tech-For-Humans-Front-end#run-it-locally).

```bash
pytest                                # no network and no model call
python scripts/eval_agent.py          # conversations and attacks, in all ten modes
python scripts/eval_agent.py --country us   # the same, with American accounts
python scripts/eval_intents.py --all  # sentences, one floor per set
```

## Left out on purpose

- **An agent framework.** The steps are few and known, and a wrong one can move a limit ([ADR 0005](docs/adr/0005-no-agent-framework.md)).
- **Token streaming.** The guard needs the whole sentence before the customer sees it ([ADR 0006](docs/adr/0006-no-token-streaming.md)).
- **A summary for the analyst written by a model.** The analyst gets the facts that the bank has, put together [by code](src/services/review_service.py).
- **Numbers with nothing behind them.** There is no "available balance", because there are no purchases, and no confidence score.

## Only good enough for a demo

| Here | In a real bank |
|---|---|
| Sign-in with an ID number (CPF, or our own Customer ID) and a birth date, as the original challenge asked | Strong authentication, and a second check before a credit change |
| The visitor plays the analyst, with no staff sign-in | Staff identity, roles, and nobody deciding their own case |
| The customer's AI connects with a token | OAuth, with consent on the bank's own page |
| Income is what the customer says it is | Proof of income, or Open Finance |
| The score table and weights come from the challenge. The American ones are our own numbers | A model validated on real defaults, with fairness checks |
| Reasons for a refusal in the style of American rules | Legal review, the official notices, and a credit report behind the decision |
| One free process that sleeps, with sessions, quotas and lockouts in memory | Several processes and a shared store |
| SQLite, rebuilt at every start | Postgres, which [CI already tests](.github/workflows/ci.yml), with backups and a retention policy |

## More to read

In English: [decisions, with the option each one rejected](docs/adr/README.md) ·
[threat model, with the test behind each control](docs/THREAT-MODEL.md) · [runbook](docs/RUNBOOK.md)

In Portuguese: [technical reference](docs/DOCUMENTACAO-TECNICA.md) ·
[the conversation](docs/CONVERSA.md) · [the model](docs/MODELO.md) and
[its cost](docs/CUSTO-DO-MODELO.md) · [how the project got here](docs/HISTORIA.md) ·
[my own account of the first version](docs/DESENVOLVIMENTO.md) ·
[what comes next](docs/PLANO-EVOLUCAO.md) · [guide for recruiters](README-RECRUTADOR.md)

It started in January 2026 as a take-home challenge. No test sentence came from a real customer.
[MIT license](LICENSE).
