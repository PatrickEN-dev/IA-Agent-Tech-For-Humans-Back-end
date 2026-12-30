# Banco Ágil: AI Banking Assistant

**English** · [Português](README.pt-BR.md)

[![CI](https://github.com/PatrickEN-dev/IA-Agent-Tech-For-Humans-Back-end/actions/workflows/ci.yml/badge.svg)](https://github.com/PatrickEN-dev/IA-Agent-Tech-For-Humans-Back-end/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.11%20%7C%203.12-blue)
![Coverage](https://img.shields.io/badge/coverage-84%25-brightgreen)
![Tests](https://img.shields.io/badge/tests-312-brightgreen)
![License](https://img.shields.io/badge/license-MIT-lightgrey)

A chat assistant for a fictional bank. It authenticates customers, checks and raises credit
limits, quotes currencies, and runs a financial interview that recalculates the credit score.

A deterministic state machine runs the conversation. The language model is used only where it
adds value, and **it never decides a number**.

**API:** FastAPI, SQLAlchemy 2 (async) · **Front end:** [Next.js 14, TypeScript, Tailwind](https://github.com/PatrickEN-dev/IA-Agent-Tech-For-Humans-Front-end)

## Try it

**[Open the live demo](https://ia-agent-tech-for-humans-frontend.vercel.app/)** and pick a demo customer: one click signs you in.
The API runs on a free plan that sleeps, so the first load can take about a minute.

The assistant speaks Portuguese. Messages to try:

| Type this | Meaning | What happens |
|---|---|---|
| `meu limite` | my limit | Shows the current limit, the score, and the highest limit that score allows |
| `quero aumentar para 15 mil` | raise it to 15,000 | Approved, sent to manual review, or denied, depending on the score |
| `ganho 8 mil e sou CLT` | I earn 8,000 as an employee | Starts the interview and recalculates the score. The limit only changes when you ask |
| `quanto está o dólar?` | what's the dollar rate? | Live rate, with a fallback rate if the API is down |
| `cancelar` | cancel | Leaves any flow and returns to the menu |

![Desktop home screen](docs/screenshots/desktop-entrada.png)

## Architecture

```mermaid
flowchart TB
    U[Customer] --> FE[Next.js<br/>chat, demo customers, input masks]
    FE -->|POST /api/unified/chat| ORC

    subgraph API[FastAPI]
        ORC[Conversation engine<br/>one flow per subject]
        ORC --> TRI[Triage<br/>ID + birth date]
        ORC --> CRE[Credit<br/>limit and increases]
        ORC --> ENT[Interview<br/>score recalculation]
        ORC --> CAM[Currency exchange]
        ORC --> CAD[Sign-up]
    end

    ORC -.->|only if the rules<br/>can't decide| LLM[LLM<br/>classify and greet]

    TRI --> REPO[(Repositories)]
    CRE --> REPO
    ENT --> REPO
    CAD --> REPO
    REPO --> DB[(SQLite / Postgres)]
```

### Rules first, LLM second

Keyword rules classify the intent first, with no network call. The model runs only when the
rules abstain. Measured on hand-labeled sentences:

**The number to trust** comes from [220 sentences](evals/intents_blind_3.jsonl) by two writers who never saw this repository,
labelled again by a second reader who agreed on all of them. With no model, the rules got 85.5% right in
Portuguese (94 of 110) and 78.2% in English (86 of 110), measured once. They gave a wrong label 7 times
in 220 and never one that starts an action. The rest they did not recognise, so they asked. Leaving out
sentences that look like a development one: 80.3% (53 of 66) and 70.6% (48 of 68).

| Rules only | Development ([EN](evals/intents_en.jsonl), [PT](evals/intents.jsonl)) | [Blind set](evals/intents_blind_2.jsonl) | Blind, unlike any development sentence |
|---|---|---|---|
| English | 99.7% (293 of 294) | 80.0% (48 of 60) | 73.0% (27 of 37) |
| Portuguese | 99.6% (254 of 255) | 81.7% (49 of 60) | 79.4% (27 of 34) |

The last column leaves out what the rules may have memorised. The blind set was written before its author read the rules,
and its mistakes are counted but never printed. Its author had read the older sets, though, and 49 of
the 120 sentences share 40% or more of their words with a development sentence, so the last column
leaves those out. The rules were
written against the development sets, so those only show that nothing regressed.

Even the last column is optimistic: the same person wrote the blind set and then improved the rules,
and with fewer than 40 sentences per language the margin is about 15 points either way.

So there is a larger check. An independent pool of 640 sentences was split by line number: the odd
lines were read to improve the rules, the even lines were not. On [the unread half](evals/pool_val.jsonl)
the rules get 70.3% right (225 of 320), abstain on 24.4% and give a wrong label on 5.3% (17), two of
them an action on the limit. On the half that was read they get 92.8% (297 of 320), and that gap is how
much they learned by heart. The unread half is still slightly optimistic, because its totals decided
which changes stayed.

Neither half tries to fool the rules, so a reviewer wrote [messages that do](evals/hostile.jsonl):
conditions, reported speech, irony, someone else's limit. The rules now act on none of them, but they
were fixed against them. The figure that counts comes from the last two groups, each run once before
any fix: 9 of 130 messages got an action nobody asked for. With the rules as they were before the
review, 37 did.

A wrong label costs more than no label. When the rules are unsure they abstain, and the message
goes to the model or to the menu. Open trivia ("who discovered Brazil?") is left to the model on
purpose, because no keyword list covers general knowledge.

CI fails if accuracy drops on any set. On the main development sets it also fails if a single label
falls below its floor, so one broken label can't hide in the average.

### The LLM never decides a number

Amounts, credit decisions and scores come from code, and so does the text that states them. The model
may only suggest a short opening line for greetings, thanks, goodbyes and the menu. Code adds the rest
word for word. Customer text goes into that prompt, so this step is open to prompt injection, and the
guard is deterministic instead of being one more instruction in the prompt:
[`src/llm/guard.py`](src/llm/guard.py) accepts the line only if every word is in a short vocabulary of
courtesy. Otherwise the customer gets the text from code. A hostile model is tested against the whole
conversation in [`tests/test_llm_in_chat.py`](tests/test_llm_in_chat.py), with no LLM call.

### Nothing changes without a yes

A request that would change the limit or the profile opens a proposal that says what will change. It
runs once, by the button or by a typed yes, and its id is the idempotency key. How the conversation
is put together: [docs/arquitetura-hibrida-v2.md](docs/arquitetura-hibrida-v2.md) (in Portuguese).

## Credit rules

| Request | Score | Result |
|---|---|---|
| Up to the ceiling for the score | any | **Approved**, and the limit changes at once |
| Between the ceiling and 1.5× the ceiling | 600 or more | **Manual review**, limit unchanged |
| Anything else | any | **Denied**, with an offer to take the interview |

Every score change writes an event in the same transaction, so each credit decision can be explained later.

## Security

- Three sign-in attempts per customer ID (not per session), then a timed lockout. The public demo personas are counted per visitor, so one visitor cannot lock them for everybody
- Rate limits on chat, sign-in and sign-up
- 15-minute JWTs on the direct endpoints
- Customer IDs masked in every log line
- An ID plus a birth date is not strong authentication. It was a requirement of the original challenge, and all data is fictional.

## Observability

- `X-Request-ID` on every request, carried into all logs of that turn
- Optional JSON logs
- `/health` reports how many turns called the model. In a full demo run of 30 turns, 2 did (6.7%).

## Run it locally

```bash
python -m venv venv
source venv/bin/activate         # Windows: .\venv\Scripts\activate

pip install -r requirements-dev.txt
cp .env.example .env             # the defaults work without any API key

python app.py                    # http://localhost:8000 (Swagger at /docs)
```

Or with Docker: `docker compose up -d`

Without `OPENAI_API_KEY`, everything still works through rules and templates.

## Tests

```bash
pytest                                    # 312 tests, no LLM calls
pytest --cov=src --cov-report=html        # coverage
python scripts/eval_intents.py            # classifier accuracy
```

**The seam with the front end.** The front lives in another repository, so the HTTP contract is a committed
file: `python scripts/export_openapi.py` writes [`docs/openapi.json`](docs/openapi.json), and
`tests/test_contract.py` fails when it is stale. The same test replays every scene of the first screen
([`docs/scenarios.json`](docs/scenarios.json), a copy of the front's file) against the API in both
languages. The front's CI compares both files with its own copy, so publish this repository first.

The front-end repository has 24 unit tests (Vitest) and 9 browser tests (Playwright).

## More documentation

The [Portuguese README](README.pt-BR.md) has the full endpoint list, test data, environment
variables and deployment notes.

## License

MIT
