# Seam: computer use through the one door

Provider: systems-manager CONN-SYSTEMS-MANAGER-COMPUTER-USE-R002
Consumer: arbora ARBORA-FLEET-R140.4
Provider: systems-manager CONN-SYSTEMS-MANAGER-COMPUTER-USE-R005
Consumer: arbora ARBORA-FLEET-R140.2
Provider: systems-manager CONN-SYSTEMS-MANAGER-COMPUTER-USE-R016
Consumer: arbora ARBORA-FLEET-R140.9
Provider: systems-manager CONN-SYSTEMS-MANAGER-COMPUTER-USE-R019
Consumer: arbora ARBORA-FLEET-R140.10
Provider: scion-sdk SCION-COMPUTER-USE-R001.1
Consumer: arbora ARBORA-FLEET-R140.10
Provider: medulla MEDULLA-COMPUTER-USE-R001.5
Consumer: arbora ARBORA-FLEET-R140.8
Provider: medulla MEDULLA-COMPUTER-USE-R001.6
Consumer: arbora ARBORA-FLEET-R140.8
Provider: medulla MEDULLA-COMPUTER-USE-R001.7
Consumer: arbora ARBORA-FLEET-R140.8
Provider: medulla MEDULLA-COMPUTER-USE-R001.10
Consumer: arbora ARBORA-FLEET-R140.8

## Wire shape

The door forwards a call and its answer unchanged. It adds the approval record to a gated call. It reads `session_id`, `state_id`, `target_class`, `scope` and `state` from the answer and appends one evidence entry with digests and sizes. The payload goes to the caller only.

## Refusal codes

Connector codes pass through unchanged. The door adds `EVIDENCE_UNAVAILABLE`, `SESSION_UNKNOWN`, `SCREEN_PROVIDER_UNAVAILABLE` and `HOST_UNKNOWN`.

## Authoritative types

The session types are in the SDK module `scion_sdk/ports/computer_use.py` (new). The evidence types are in the engine module `crates/medulla-work-types/src/computer_use_evidence.rs` (new).

## Test vectors

`tests/fleet/test_computer_use_sessions.py` (planned) holds a native and a remote fixture provider, a refused append and a silent provider.
