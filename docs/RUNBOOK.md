# Runbook

For whoever keeps the demo running. The API is one container on Render ([`render.yaml`](../render.yaml)).
The front end is on Vercel and forwards `/api/*` to it. No state survives a restart, and that is by
design ([ADR 0004](adr/0004-sqlite-with-reset.md)).

## Is it working?

| Question | Where to look |
|---|---|
| Is the process up? | `GET /health/live` answers `alive` and checks nothing else |
| Can it serve a visitor? | `GET /health/ready` answers 200, or 503 with the reason in `database` |
| Is the model on? | `mode` in `/health/ready`: `full`, or `rules_only` with a `reason` |
| Which version is this? | `commit` in `/health/ready` |
| Does each visitor have their own quota? | `visitor_address` in `/health/ready`: `connection` means that `PROXY_SECRET` is missing. `proxy` only means that the API has one: step 5 below shows whether it matches the front end's |
| What happened in one request? | Filter the logs by `request_id`. Every answer has it in `X-Request-ID` |

For a full check, run `python scripts/smoke_http.py https://the-api-address`, or start the
"Smoke pós-deploy" workflow in GitHub. It signs in as a demo customer and creates nothing else.

## First deploy

1. Create the service from [`render.yaml`](../render.yaml). Render draws `JWT_SECRET_KEY` by itself.
2. Draw the proxy secret: `python -c "import secrets; print(secrets.token_urlsafe(48))"`.
3. Put the same value in `PROXY_SECRET` on Render and on Vercel. Render asks for it only when it creates
   the service. If the service exists, add it in the dashboard. On Vercel the name must not start with
   `NEXT_PUBLIC_`, or it would be sent to browsers. Vercel also needs `BACKEND_URL`, the address of the API:
   the production build stops without it.
4. Optional: add `OPENAI_API_KEY` or `ANTHROPIC_API_KEY`. With both, the second one is the reserve.
5. Run the smoke test. Then check the quota: open `/api/signup/suggested-cpf` on the front-end address
   six times. The sixth answer is 429. From a phone on mobile data, the first one must be 200. If it is
   429, the two secrets do not match, or one side has none.

If the service was created by hand, Render does not read `render.yaml`. In its dashboard, set the health
check path to `/health/ready` and copy the variables from that file.

## When something is wrong

| Symptom | Likely cause | What to do |
|---|---|---|
| Deploy fails, log says `JWT_SECRET_KEY` | `DEMO_MODE=false` with a secret that is missing, short, repetitive or written by hand | Set a new one, with the command above |
| Deploy fails, log says `PROXY_SECRET` | The value is short, repetitive or written by hand | Draw one, with the command above, for both sides |
| Log warns `JWT_SECRET_KEY is missing or weak` | The demo drew a random one and goes on. Tokens end at the next restart, as sessions do | Nothing. To keep the same one, set it with the command above |
| Deploy fails, log says `DATABASE_URL` | The address is as the provider gives it: `postgres://`, or with `sslmode` | Start it with `postgresql+asyncpg://`. In place of `sslmode=require`, write `ssl=require` |
| Deploy fails, last line is `ConnectionRefusedError`, `TimeoutError` or `gaierror` | The Postgres in `DATABASE_URL` cannot be reached | Check that it is running, and its host and port |
| Deploy fails, log says `SANDBOX_MAX_LIVE` | It is lower than `MAX_LIVE_SESSIONS`, so open conversations would lose their account | Delete both to go back to 500, or give them the same value |
| Deploy fails, log says `CSV de seed ausente` | `DATA_DIR` points to a folder without the CSVs | Delete it, or set `src/data` |
| Deploy fails, log says `Limite invalido` | A `RATE_LIMIT_*` value that is not like `60/minute` | Fix the value |
| Deploy fails, log says `diverge da politica` | The score CSV was edited without a new policy version | [ADR 0007](adr/0007-policy-versions.md) |
| Deploy fails, log says `Reset recusado` | `DEMO_RESET_ON_START=true` with a Postgres address | Set it to `false`. Never allow the reset on a database with real data |
| Deploy fails, log says `validation error for Settings` and none of the above | A value of the wrong kind. An empty one counts too. The next line has the name, in lower case, and what it expects | Fix the value, or delete the variable to get the default |
| `/health/ready` says `unavailable` | The database does not answer in 2 seconds | Check `DATABASE_URL` and the database |
| `/health/ready` says `empty` | The seed did not run | Restart, and read the first lines of the log |
| `rules_only`, reason `budget_spent` | `LLM_DAILY_TOKEN_BUDGET` is used up | Nothing breaks. It returns at midnight UTC, or after a restart |
| `rules_only`, reason `rate_limited` | More than `LLM_CALLS_PER_MINUTE` | It returns within a minute. If it repeats, look for a flood |
| `rules_only`, reason `breaker_open` | The provider failed three times in a row | It tries again after 30 seconds. Check the provider's status page |
| `rules_only`, reason `disabled` | No key, or `LLM_ENABLED=false` | Expected without a key |
| Many visitors get 429 at once | `PROXY_SECRET` is missing or different on the two sides | Steps 2, 3 and 5 of the first deploy |
| Exchange rates are refused or old | Both providers are down | Nothing to do. The assistant says so instead of guessing |
| First visit takes about 35 seconds | The free plan was asleep | Expected |

## Routine

- **Turn the model off now:** `LLM_ENABLED=false` on Render, then restart. It wins over the old name,
  `USE_LANGCHAIN`. The assistant goes on with rules.
- **Let customers connect their own assistant:** `MCP_ENABLED=true`, then restart. It costs about 27 MB
  ([ADR 0008](adr/0008-bring-your-own-ai.md)). Only set `MCP_PUBLIC_URL` if the API has its own domain.
- **More visitors at the same time:** raise `MAX_LIVE_SESSIONS` and `SANDBOX_MAX_LIVE` together. The first is
  how many conversations stay in memory, the second how many private copies of demo customers stay in the
  database. Both are 500, and each signed-in demo visitor needs one of each. When the memory is full,
  the oldest visitors who have not signed in leave first.
- **Any restart or deploy:** open conversations end, and the demo data goes back to the start. Visitors
  see a message about it.
- **Rotate `JWT_SECRET_KEY`:** change it on Render. Every open token stops working.
- **Rotate `PROXY_SECRET`:** change it on Render, then on Vercel. Between the two, visitors share one
  quota. Nothing else fails.
- **A key leaked:** revoke it at the provider first. Then change it on Render. Removing it from the
  repository does not help by itself.
- **A model is retired:** add it to `RETIRED_MODELS` in
  [`src/llm/providers.py`](../src/llm/providers.py), with its replacement, and update the setting on
  Render.
- **The `audit` job failed:** a package has a new advisory. Take the Dependabot pull request, or raise
  the version in [`requirements.txt`](../requirements.txt).
- **Go back to an older version:** use the rollback button on Render. On Postgres, first check whether
  the version in between had a migration.

## Moving to Postgres

Set `DATABASE_URL=postgresql+asyncpg://...`, `DEMO_RESET_ON_START=false` and `DEMO_MODE=false`. If the
database asks for TLS, end the address with `?ssl=require`. The boot applies the pending migrations. With
`DEMO_MODE=false` the public demo customers and the sign-up are closed, and `JWT_SECRET_KEY` becomes
mandatory. Keep one process: sessions, quotas and lockouts are in its memory.
