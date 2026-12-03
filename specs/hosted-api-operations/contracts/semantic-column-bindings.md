# Contract — column vector bindings

Provider: arbora ARBORA-OPS-R984
Consumer: arbora ARBORA-OPS-R984
Provider: medulla MEDULLA-FEDERATED-QUERY-R077.2
Consumer: overstory OVERSTORY-APPS-R001.3

## Wire shape

- `semantic.bindings.list`, `.bind` and `.unbind` forward the `SemanticIndex` ops `ListBindings`, `Binding`, `LiveGeneration`, `AdmitBinding` and `DropBinding` as the verified caller; a write returns the binding as the engine reads it back.

## Refusal codes

- `COLUMN_UNKNOWN` and not-embeddable refusals pass through unchanged; `UNAVAILABLE` naming the missing request field while the pin lacks it.

## Authoritative types

The engine's `SemanticBinding` record.

## Test vectors

`tests/api/test_semantic_bindings_served.py`.
