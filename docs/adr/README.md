# Architecture decision records

One page each. Every record names the option that was rejected and links to the file or test that
proves the decision is in force. [`tests/test_docs.py`](../../tests/test_docs.py) fails if a linked
file or a named test disappears.

| # | Decision | Rejected |
|---|---|---|
| [0001](0001-rules-before-model.md) | Rules read the message first, the model reads what is left | The model classifies everything |
| [0002](0002-opening-line-only.md) | The model writes one opening line, code writes the facts | Rewriting the whole answer |
| [0003](0003-propose-and-confirm.md) | A change is proposed, confirmed, and applied once | Acting on the first message that looks like a request |
| [0004](0004-sqlite-with-reset.md) | SQLite with a reset for the demo, Postgres supported | Postgres everywhere |
| [0005](0005-no-agent-framework.md) | A state machine and plain classes | An agent framework or a swarm |
| [0006](0006-no-token-streaming.md) | Answers arrive whole | Streaming tokens |
| [0007](0007-policy-versions.md) | The credit policy is versioned code | Rules in the database or in a prompt |
| [0008](0008-bring-your-own-ai.md) | The customer's own assistant can read and propose over MCP, never confirm | A tool that confirms, protected only by a prompt |
| [0009](0009-country-and-currency.md) | The account has a country, the screen has a language | Deciding the country by the language |
