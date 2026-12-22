# Committing a completion verdict

Seam between `ARBORA` and the repositories named below. The medulla side of the seam is `decision-engine/contracts/completion-verdict.md` in the medulla repository; this file is the arbora side and holds no second definition of the engine behaviour.

Provider: medulla MEDULLA-DECISION-ENGINE-R121.101.3
Provider: medulla MEDULLA-DECISION-ENGINE-R121.101.5
Consumer: arbora ARBORA-OPS-R890.7

## Wire shape

- `ARBORA-OPS-R890.7`: `Decide` of kind `completion_verdict`, then `DecisionLog` op `commit` with the sealed record unchanged. Wire change: no.

## Refusal codes

- `ACCESS_DENIED`: the run principal may not write a decision, or names another tenant.
- `IDEMPOTENCY_CONFLICT`: the engine holds the same record id with other content.

## Authoritative types

- The sealed decision record and `CompletionVerdict` are engine types; arbora forwards them without a copy of the shape.

## Test vectors

- `tests/api/test_completion_verdict_commit.py::test_a_verdict_is_committed_once_before_the_harness_reads_it`.
- The provider tests named in the medulla contract are the shared vectors.
