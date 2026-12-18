# Tensor inference endpoint

Seam between the model registry entry of a remote tensor service, the SDK client that calls it and the engine inference provider that consumes both.

Provider: arbora ARBORA-CAPACITY-R757
Provider: scion-sdk SCION-CENTRALIZED-CAPABILITIES-R062
Consumer: medulla MEDULLA-MODEL-SERVING-R007

## Wire shape

- Registry entry: `{kind: "tensor", base_url, artifact_digest, class: "cpu" | "accelerator", max_payload_bytes, max_deadline_ms, api_key_env, capacity}`.
- Request: artifact digest, input tensors (name, element type, shape, bytes or blob reference), latency class, deadline in milliseconds and an idempotency key.
- Response: the artifact digest the service ran, output tensors in the same encoding and the service latency.

## Refusal codes

- `MODEL_ENDPOINT_UNREGISTERED`: no entry names the endpoint.
- `MODEL_ENDPOINT_PIN_MISSING`: an entry has no artifact digest.
- `MODEL_ENDPOINT_CAPACITY_EXCEEDED`: the engine-decided limit is reached.
- `INFER_ENDPOINT_DIGEST_MISMATCH`, `INFER_ENDPOINT_DEADLINE_EXCEEDED`, `INFER_OUTPUT_SIGNATURE_MISMATCH`: engine side refusals.

## Authoritative types

- `arbora/core/model_registry.py` (planned by R757).
- The tensor client of the connector SDK (planned by SCION-CENTRALIZED-CAPABILITIES-R062).
- `crates/medulla-tensor/src/blob.rs` in medulla for the tensor encoding.

## Test vectors

`tests/core/test_model_registry_tensor.py::test_a_tensor_entry_carries_its_pin_class_and_limits` (planned); the shared fixture holds one entry, one request and one response.
