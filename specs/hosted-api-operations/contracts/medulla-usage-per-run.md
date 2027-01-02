# Seam: Usage counts of each run

Seam between `usage.read` in this repository and the engine read of session usage. Owner row: `MEDULLA-ORCH-VOCAB-R826`.

Provider: medulla MEDULLA-ORCH-VOCAB-R826
Consumer: arbora ARBORA-OPS-R024.3.4

## Wire shape

The session usage result gains `turns`, one record for each committed run of the context with `run_id`, `turn_index` and `counts`.

## Refusal codes

- `ACCESS_DENIED` for a context of another person.

## Authoritative types

- The usage types of the engine.

## Test vectors

- `tests/api/test_usage_served.py::test_each_turn_has_its_own_counts_and_a_missing_one_stays_missing` (planned).
