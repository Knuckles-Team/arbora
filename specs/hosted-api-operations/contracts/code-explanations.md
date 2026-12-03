# Contract — code explanation reads

Provider: arbora ARBORA-OPS-R986
Consumer: arbora ARBORA-OPS-R986
Provider: medulla MEDULLA-MEDIA-VOCAB-R001.103
Consumer: overstory OVERSTORY-APPS-R001.8

## Wire shape

- `code.explanations.get` and `.notes` forward `CodeExplanationRead` and `CodeExplanationNotes`; a denied source span reads `denied`; notes are ascending execution notes, never model reasoning.

## Refusal codes

- `STALE_REVISION` for a digest or revision that does not match the stored explanation; `UNAVAILABLE` while the engine lacks the reads.

## Authoritative types

The engine's code explanation and note records.

## Test vectors

`tests/api/test_code_explanations_ops.py`.
