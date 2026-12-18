# Served inference

Seam between the engine's inference method and the served operation `model.infer`.

Provider: medulla MEDULLA-MODEL-SERVING-R006
Consumer: arbora ARBORA-OPS-R995

## Wire shape

- Request: artifact id, input tensors (inline up to 8 MiB or by blob reference), latency class and an idempotency key.
- Response: output tensors or references, the run record id and the cached flag.

## Refusal codes

- Engine: `INFER_ARTIFACT_NOT_ACTIVE`, `INFER_INPUT_SIGNATURE_MISMATCH`, `INFER_DEADLINE_UNMEETABLE`, `INFER_FORBIDDEN`, `INFER_UNAVAILABLE`.
- Door: `FORBIDDEN` for a caller without `model:infer`; `INVALID_ARGUMENT` for an oversize inline input.

## Authoritative types

- `arbora/api/ops/models.py` (planned by R995).
- `Method::Infer` in the engine wire crate (planned by MEDULLA-MODEL-SERVING-R006).

## Test vectors

`tests/api/test_model_infer_op.py::test_infer_returns_outputs_and_the_run_record_id` (planned); the shared fixture holds one request and its answer.
