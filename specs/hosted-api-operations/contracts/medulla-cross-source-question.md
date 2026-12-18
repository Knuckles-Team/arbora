# Seam: Cross-source question

Seam between `ARBORA-OPS-R995` in this repository and Medulla. Owner rows: `MEDULLA-CQ-XSRC-R008.4` in the medulla repository.

Provider: medulla MEDULLA-CQ-XSRC-R008.4
Consumer: arbora ARBORA-OPS-R995

## Wire shape

The engine serves `CrossSourceQuestion` and returns a `CrossSourceReport`. `CrossSourceReport` is not a method id.

## Refusal codes

- `UNAVAILABLE`: the engine refuses the method; the refusal names it.

## Authoritative types

- Medulla `MethodCrossSourceQuestionParams`.
- `arbora/api/ops/query.py`: `query.cross_source_report`.

## Test vectors

- `tests/api/test_query_wire.py::test_cross_source_question_is_a_served_method_id`.
