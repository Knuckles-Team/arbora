# Seam: one time unit for as-of reads and fact intervals

Provider: medulla MEDULLA-DURABLE-KERNEL-R078.2
Consumer: arbora ARBORA-OPS-R897.9

Every stamp of a node or edge (valid from, valid until, transaction from, transaction to) is UTC milliseconds since the epoch, and the UQL `AS OF` literal is milliseconds. Arbora converts a caller's RFC 3339 instant to milliseconds once, at the door, and sends only milliseconds.

## Wire shape

`query.as_of{query, axis, ts}` sends the engine method `UnifiedQuery` with the text `query` followed by one stage: `|> VALID AS OF @<ms>` for axis `valid`, or `|> AS OF TX @<ms>` for axis `tx`. `ts` is an RFC 3339 string or an integer of milliseconds. `fact.supersede` sends `SupersedeEdge{source_id, target_id, properties_msgpack, prior_source, prior_target, prior_relationship, valid_at, tx_now}` and `fact.invalidate` sends `InvalidateEdge{source_id, target_id, relationship, invalid_at, tx_now}`; every time field is milliseconds.

## Refusal codes

- `TIME_UNIT_AMBIGUOUS`: an integer literal with fewer than 12 digits. The engine refuses it; arbora refuses it first, before the call, with the same code.
- `AS_OF_STAGE_PRESENT`: arbora refuses a `query` that already holds an `AS OF` stage, before the call.
- `EDGE_ALREADY_CLOSED`: the engine refuses to close a closed interval. Arbora passes it through.

## Authoritative types

- Provider: medulla `crates/medulla-uql/src/grammar.rs` (the `AS OF` stage) and `crates/medulla-protocol-types/src/protocol/method/method_01.rs` (`SupersedeEdge`, `InvalidateEdge`).
- Consumer: arbora `arbora/api/ops/memory_intent.py` and `arbora/api/ops/facts.py` (new).

## Test vectors

- Consumer: `tests/api/test_memory_intent_ops_served.py::test_memory_ops_through_the_door_with_as_of_and_supersede_preview` (new).
- Provider: the unit gate test of `MEDULLA-DURABLE-KERNEL-R078.2` in the medulla repository.
