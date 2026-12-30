# 0004. SQLite with a reset for the demo, Postgres supported

**Status:** accepted, 2026-12-30.

## Context

The demo runs on one free process whose disk is erased on every deploy. All its data is fictional.
A real deployment would need a database that survives.

## Decision

- **Demo:** SQLite, rebuilt from the CSV files at every boot (`DEMO_RESET_ON_START=true` in
  [`render.yaml`](../../render.yaml)). Every visitor finds the same starting point.
- **Anything else:** the same code on Postgres, with Alembic migrations applied at boot and no reset.

A reset is destructive, so it is off by default and refused outside SQLite unless a second setting
allows it (`test_reset_is_refused_outside_sqlite` in
[`tests/test_seed_and_migrations.py`](../../tests/test_seed_and_migrations.py)).

## Rejected: Postgres everywhere

It would be closer to production. A free Postgres that expires or sleeps would be one more thing that
can take the demo down, and it would keep data that nobody needs.

## Consequences

- SQLite writes one transaction at a time, so it cannot prove that races are handled. The `postgres`
  job in [`ci.yml`](../../.github/workflows/ci.yml) runs
  [`tests/test_database.py`](../../tests/test_database.py) on a real Postgres:
  `test_races_on_the_real_driver`, `test_schema_matches_the_models` and the rest.
- SQLite ignores foreign keys unless told otherwise. [`src/db/session.py`](../../src/db/session.py)
  turns them on for each connection (`test_deleting_a_copy_leaves_no_orphans`, same test file).
- Sessions, rate limits and lockouts live in memory. A restart clears them, and a second process would
  not share them. Running more than one process needs a shared store first.
