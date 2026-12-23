# Tensor inference endpoint

Seam between `ARBORA` and the repositories named below. The medulla side of the seam is `model-serving/contracts/tensor-inference-endpoint.md` in the medulla repository; this file is the arbora side and holds no second definition of the engine behaviour.

Provider: arbora ARBORA-CAPACITY-R757
Consumer: medulla MEDULLA-MODEL-SERVING-R007
Consumer: scion-sdk SCION-CENTRALIZED-CAPABILITIES-R062

## Wire shape

- `ARBORA-CAPACITY-R757`: operations `models.endpoint.register` (verb manage, scope `model:manage`), `models.endpoint.get` (verb ask, scope `kg:read`), `models.endpoint.admit` (verb act, scope `model:infer`); request and answer bodies are the types above; the refusal codes are the engine-visible strings of the seam. `deadline_ms` is the remaining time of the caller's own transport deadline, counted from the arrival of the request; `expires_at_ms` is the clock of arbora at admission plus `deadline_ms` plus 5000. Wire change: yes (three new operations).

## Refusal codes

- `MODEL_ENDPOINT_UNREGISTERED`: the endpoint name is not in the registry of the caller tenant.
- `MODEL_ENDPOINT_CAPACITY_EXCEEDED`: the in-flight calls of the endpoint already equal `max_concurrency`, or the request payload exceeds `max_payload_bytes`, or a new name would be endpoint 101 of the tenant; `scope` is `calls`, `payload` or `endpoints` and `limit` is the bound.
- `INVALID_ARGUMENT`: the endpoint does not list the `latency_class`, or `deadline_ms` is missing or outside 1 to 600000; the details name the field. The caller does not retry it.

## Authoritative types

- `ARBORA-CAPACITY-R757`: `TensorEndpoint` (frozen model: `name: str`, `url: AnyHttpUrl`, `artifact_digest: str`, `max_concurrency: int`, `max_payload_bytes: int`, `latency_classes: list[Literal["control","interactive","bulk"]]`, `credential_ref: str`); `AdmitRequest` (`name`, `artifact_digest`, `payload_bytes`, `latency_class`, `deadline_ms: int`, `idempotency_key`); `AdmitReceipt` (`token: str`, `endpoint: str`, `expires_at_ms: int`).

## Test vectors

- `tests/api/test_model_endpoint_registry.py::test_register_admit_and_release_hold_the_bounds_and_refuse_by_name`.
- The provider tests named in the medulla contract are the shared vectors; each side proves its calls against the same requests and refusal codes.
