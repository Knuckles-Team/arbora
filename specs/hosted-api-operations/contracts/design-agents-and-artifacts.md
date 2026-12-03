# Contract — design agents and artifacts

Provider: arbora ARBORA-OPS-R985
Consumer: arbora ARBORA-OPS-R985
Provider: medulla MEDULLA-MEDIA-VOCAB-R001.104
Consumer: overstory OVERSTORY-APPS-R037.1
Consumer: overstory OVERSTORY-APPS-R037.2
Consumer: overstory OVERSTORY-APPS-R037.3
Consumer: overstory OVERSTORY-APPS-R001.7

## Wire shape

- `design.agents.list` joins the executables found on the host `PATH` among `design.executables` to the engine's `DesignSkillSequenceRead`; `design.artifacts.get` reads one artifact by blob reference.

## Refusal codes

- `NOT_FOUND` for a reference the caller cannot read; `UNAVAILABLE` while the engine lacks the reads.

## Authoritative types

The engine's design skill sequence and artifact records.

## Test vectors

`tests/api/test_design_ops.py`.
