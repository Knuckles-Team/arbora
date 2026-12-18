# Seam: contradiction list and resolve over the belief surface

Provider: medulla MEDULLA-DECISION-ENGINE-R700.8
Consumer: arbora ARBORA-OPS-R897.10

The engine detects contradictions, ranks the two edges of each, and closes the losing interval when a contradiction resolves. Arbora serves the review: it lists open contradictions of the caller's tenant and carries one reviewer decision to the engine. Arbora ranks nothing and closes no interval itself.

## Wire shape

List request: `{status: "open" | "resolved", limit, cursor?}` answered by `{items: [{contradiction_id, edges: [EdgeRef, EdgeRef], status, detected_at_ms}], next_cursor?}`.

Resolve request: `{contradiction_id, decision: {winner_edge_id} | {abstain: true}, resolved_by, idempotency_key}`, where `resolved_by` is the verified principal that the engine takes from the request claims. Answer: `{contradiction_id, status, closed: [{edge, valid_from_ms, valid_until_ms, tx_to_ms}]}`. A winner closes the loser with `valid_until` equal to the winner's `valid_from` and `tx_to` equal to the engine now, in one mutation batch. An abstain closes nothing and the status stays `open`.

The engine method names are those of the belief surface that `MEDULLA-DECISION-ENGINE-R700.8` fixes; this contract holds the request and answer shapes arbora relies on.

## Refusal codes

- `CONTRADICTION_UNKNOWN`: no contradiction with that id for the tenant.
- `CONTRADICTION_ALREADY_RESOLVED`: the contradiction is `resolved`.
- `CONTRADICTION_WINNER_INVALID`: the winner is neither edge, or a winner and an abstain are both given.
- `ACCESS_DENIED`: the engine answers a foreign tenant's item as it answers an absent one.

## Authoritative types

- Provider: medulla `crates/medulla-h-decide/src/decide/belief_revise.rs` and `crates/medulla-epistemic/src/belief_revision.rs`.
- Consumer: arbora `arbora/api/ops/contradictions.py` (new).

## Test vectors

- Consumer: `tests/api/test_contradiction_ops_served.py::test_resolve_closes_the_loser_and_names_the_principal` (new).
- Provider: `tests/memory_temporal_served.rs` of `MEDULLA-DECISION-ENGINE-R700.8` in the medulla repository.
