# Seam: evaluation facts

Provider: medulla MEDULLA-DECISION-ENGINE-R912.2
Consumer: arbora ARBORA-OPS-R929.1
Provider: medulla MEDULLA-DECISION-ENGINE-R912.1
Consumer: arbora ARBORA-OPS-R929.2
Provider: medulla MEDULLA-DECISION-ENGINE-R912.4
Consumer: arbora ARBORA-OPS-R929.3

## Wire shape

A record of a difference has the case digest, the graders, their verdicts and its state. A set has its digest and its version. A sign has the id of the answer, its kind and a digest of the note.

## Refusal codes

The codes of the engine pass through unchanged.

## Authoritative types

The engine module `crates/medulla-decision-stats-records/src/decision/eval_facts.rs` (new) owns the types.

## Test vectors

`tests/api/test_eval_ops.py` (planned).
