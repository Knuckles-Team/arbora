# Seam: engine capacity decisions served to the host

Provider: medulla MEDULLA-DECISION-ENGINE-R825
Provider: medulla MEDULLA-DECISION-ENGINE-R905
Consumer: arbora ARBORA-CAPACITY-R752
Consumer: arbora ARBORA-CAPACITY-R750.756

## Wire shape

The engine decides capacity; the host applies it. For per-model concurrency (`ARBORA-CAPACITY-R752`), `ModelCapacityGate` asks `Decide` with `model_capacity` for each model endpoint and applies the returned `effective_limit`, breaker state and granted group slots; with no decision the fallback limit is 1. For fleet admission (`ARBORA-CAPACITY-R750.756`), the reservation transport of `ARBORA-CAPACITY-R750.755` carries the admission request (model endpoint, the endpoint's configured concurrent-agent limit, reserved chat share, agent class) and the engine answers admit, queue or refuse (`MEDULLA-DECISION-ENGINE-R905`). arbora holds no AIMD or admission constants of its own.

## Refusal codes

`CAPACITY_LIMIT_REACHED` when the limit is exhausted with no queue slot; `PARAMETER_INVALID` for a limit below one (the admission seam). The gateway seam falls back to `FALLBACK_MODEL_LIMIT = 1` when no decision exists.

## Authoritative types

The capacity answer shape (`effective_limit`, breaker, granted) is the engine's; the reservation record is the `ARBORA-CAPACITY-R750.755` transport type; the admission decision parameters follow the `MEDULLA-DECISION-ENGINE-R825` capacity shape.

## Test vectors

`tests/fleet/test_model_capacity.py::test_limit_comes_from_engine_decision` proves the gateway seam against a recorded medulla engine; `tests/fleet/scaling/test_admission_reservation.py::test_background_admissions_stay_within_the_received_limit` proves the admission seam.
