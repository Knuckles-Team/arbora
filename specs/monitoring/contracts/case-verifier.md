# Seam: the case verifier port that guards a silence

Provider: scion-sdk SCION-CONNECTOR-CONTROL-R950
Consumer: arbora ARBORA-MONITORING-R033

Arbora serves no verifier. The connector calls the SDK port `verify_case(case_id, fingerprint, principal)`, and the port reads the engine case lookup `MEDULLA-DECISION-ENGINE-R911.8` through the Medulla client adapter. Arbora supplies the case id, the fingerprint and the lease holder principal in its silence call and nothing else.

## Wire shape

The answer is `{exists, terminal, holds_lease, fingerprint_matches}`. With no answer the connector refuses.

## Refusal codes

`SILENCE_CASE_UNKNOWN`, `SILENCE_CASE_UNVERIFIABLE` and `SILENCE_NOT_OWNED` from the connector guard; `CASE_VERIFIER_UNAVAILABLE` from the port.

## Authoritative types

The port: `SCION-CONNECTOR-CONTROL-R950` on the scion-sdk branch `spec/native-monitoring`, planned. The case record: `MEDULLA-DECISION-ENGINE-R911.6`.

## Test vectors

`tests/monitoring/test_silence.py::test_unknown_case_is_refused` (planned).
