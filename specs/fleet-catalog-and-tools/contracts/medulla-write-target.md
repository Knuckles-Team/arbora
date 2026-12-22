# Contract — write target of a declared concept

Provider: medulla MEDULLA-SRC-AUTH-R014.4
Provider: medulla MEDULLA-SRC-AUTH-R014.3
Provider: medulla MEDULLA-SRC-AUTH-R014.5
Consumer: arbora ARBORA-FLEET-R150.1
Consumer: arbora ARBORA-FLEET-R150.2
Consumer: arbora ARBORA-FLEET-R150.3
Consumer: arbora ARBORA-FLEET-R150.4

## Wire shape

Arbora calls the engine method `SourceCoverage` with the classes of the write and reads `write_targets`: `{class, facet, source, rank, fallback_from, premises}` or `{class, facet, refused}`. The approval forwards the governed source authority change for named rows.

## Refusal codes

`WRITE_TARGET_UNDECLARED`, `WRITE_TARGET_UNCONFIGURED`, `WRITE_TARGET_AMBIGUOUS` pass through unchanged. Arbora adds `WRITE_NOT_AUTHORITY`, `WRITE_AUTHORITY_UNAVAILABLE`, `WRITE_TARGET_UNAVAILABLE` and `MIRROR_WRITE_INVALID`.

## Authoritative types

`WriteTarget` in the engine crate `medulla-identity-core-types-relations`, mirrored in the published engine client.

## Test vectors

The engine test `tests/federated/test_write_target_served.py` and the arbora test `tests/served/test_write_authority_served.py` (both planned) use the same three states.
