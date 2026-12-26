# Contract — facts of an address and declared alternatives

Provider: meristem MERISTEM-RUN-R039
Provider: meristem MERISTEM-RUN-R040
Provider: meristem MERISTEM-RUN-R040.2
Provider: meristem MERISTEM-RUN-R041
Consumer: arbora ARBORA-A2A-R050
Consumer: arbora ARBORA-A2A-R051

## Wire shape

With each call of a run the harness gives arbora two facts: whether the run read private data, and the addresses that the person or an outside public source gave. Arbora judges with them. For the second row arbora gives the harness its declarations and the ids that were withdrawn. The harness gives back each alternative that was taken: `{"id": "<id>", "for": "<step>", "when": "<condition>", "code": "<fault code or null>", "loss": ["<loss>"]}`.

## Refusal codes

- `ALTERNATIVE_NOT_DECLARED`: a step named a way that the run does not have.
- `ALTERNATIVE_NOT_ALLOWED`: a declaration covers a refusal, a change or a fault that is not listed.

## Authoritative types

- Provider: `Alternative`, `Shortcut` and `Taken` in `meristem/core/alternatives.py`; the vocabulary is `MEDULLA-ORCH-VOCAB-R824`.
- Consumer: `arbora/agent_host/` and the workflows of arbora.

## Test vectors

- Consumer: `tests/agent_runs/test_declared_ways.py::test_each_listed_place_ends_with_its_fault_or_names_its_way` (planned).
- Provider: `tests/runtime/test_alternatives.py` in the harness (planned).
