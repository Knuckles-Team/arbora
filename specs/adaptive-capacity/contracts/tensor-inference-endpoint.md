# Tensor inference endpoint

Seam between `ARBORA` and the repositories named below. The medulla side of the seam is `model-serving/contracts/tensor-inference-endpoint.md` in the medulla repository; this file is the arbora side and holds no second definition of the engine behaviour.

Provider: arbora ARBORA-CAPACITY-R757
Consumer: medulla MEDULLA-MODEL-SERVING-R007
Consumer: scion-sdk SCION-CENTRALIZED-CAPABILITIES-R062

## Wire shape

- `ARBORA-CAPACITY-R757`: operations `models.endpoint.register` (verb manage, scope `models:admin`), `models.endpoint.get` (verb ask, scope `kg:read`), `models.endpoint.admit` (verb act, scope `models:invoke`); request and answer bodies are the types above; the refusal codes are the engine-visible strings of the seam. Wire change: yes (three new operations).

## Refusal codes

- `MODEL_ENDPOINT_UNREGISTERED`: the endpoint name is not in the registry of the caller tenant.
- `MODEL_ENDPOINT_CAPACITY_EXCEEDED`: the in-flight calls of the endpoint already equal `max_concurrency`, or the request payload exceeds `max_payload_bytes`.

## Authoritative types

- `ARBORA-CAPACITY-R757`: `TensorEndpoint` (frozen model: `name: str`, `url: AnyHttpUrl`, `artifact_digest: str`, `max_concurrency: int`, `max_payload_bytes: int`, `latency_classes: list[Literal["interactive","control","batch"]]`, `credential_ref: str`); `AdmitRequest` (`name`, `artifact_digest`, `payload_bytes`, `latency_class`, `idempotency_key`); `AdmitReceipt` (`token: str`, `endpoint: str`, `expires_at_ms: int`).

## Test vectors

- `tests/api/test_model_endpoint_registry.py::test_register_admit_and_release_hold_the_bounds_and_refuse_by_name`.
- The provider tests named in the medulla contract are the shared vectors; each side proves its calls against the same requests and refusal codes.
