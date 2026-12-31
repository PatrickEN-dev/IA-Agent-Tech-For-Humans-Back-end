# 0007. The credit policy is versioned code

**Status:** accepted, 2026-12-30.

## Context

A customer asks in March why a request was denied in January. If the rules changed in February, the
answer depends on which rules were used.

## Decision

All credit rules live in [`src/policy/credit_policy.py`](../../src/policy/credit_policy.py) as pure
functions over one frozen object with a version. They use no database, clock, language or model. Every
decision stores the version and the id of the rule that decided it
(`test_decision_record_is_complete` in
[`tests/test_decision_service.py`](../../tests/test_decision_service.py)).

The challenge delivers the score table as a CSV. The table in the CSV must match the policy, or the
boot stops (`test_bad_csv_stops_the_boot` in
[`tests/test_seed_and_migrations.py`](../../tests/test_seed_and_migrations.py)). Otherwise one version
number could mean two sets of rules.

Since [ADR 0009](0009-country-and-currency.md) there are two such objects, one for each country. The American one is in
[`us_policy.py`](../../src/policy/us_policy.py), has versions of its own, and its score table is not in a CSV.

## Rejected

- **Rules in a table that an operator edits.** Flexible, but a change would have no review, no test and
  no history unless we built all three.
- **Rules in a prompt.** The same input could give two answers, and nobody could say which rule applied.

## Consequences

- Changing a number means a new version, a pull request and a deploy.
- The same functions simulate a request without writing anything, and the simulation is tested against
  the real decision (`test_simulation_matches_the_real_decision`, in the decision tests).
- Only the current version can be evaluated. Old decisions keep their reasons and their version, but
  re-running them under an old policy would need the old code.
