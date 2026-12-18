# Seam: governed actions

Provider: medulla MEDULLA-ORCH-VOCAB-R821
Provider: medulla MEDULLA-ORCH-VOCAB-R821.3
Provider: medulla MEDULLA-ORCH-VOCAB-R821.4
Provider: medulla MEDULLA-ORCH-VOCAB-R821.6
Provider: medulla MEDULLA-ORCH-VOCAB-R821.10
Provider: medulla MEDULLA-ORCH-VOCAB-R811
Provider: medulla MEDULLA-UNIFIED-DATA-PLANE-R766.1
Provider: medulla MEDULLA-UNIFIED-DATA-PLANE-R766.2
Provider: medulla MEDULLA-BUSINESS-OPS-R004
Provider: scion-sdk SCION-CONNECTOR-CONTROL-R944
Provider: scion-sdk SCION-CONNECTOR-CONTROL-R948.1
Provider: scion-sdk SCION-CONNECTOR-CONTROL-R948.2
Consumer: arbora ARBORA-OPS-R997
Consumer: arbora ARBORA-OPS-R997.1
Consumer: arbora ARBORA-OPS-R997.2
Consumer: arbora ARBORA-OPS-R997.3
Consumer: arbora ARBORA-OPS-R997.4
Consumer: arbora ARBORA-OPS-R997.5
Consumer: arbora ARBORA-OPS-R997.6
Consumer: arbora ARBORA-OPS-R992
Consumer: arbora ARBORA-OPS-R992.1
Consumer: arbora ARBORA-OPS-R992.2
Consumer: arbora ARBORA-OPS-R993
Consumer: arbora ARBORA-OPS-R993.1
Consumer: arbora ARBORA-OPS-R918.8

## Wire shape

Arbora calls `GovernedActionPropose`, `GovernedActionTransition` and `GovernedActionRead` of the engine client with the tenant from the verified request. It never sends a tenant it read from a proof. The record, the states and the guards are the medulla contract `specs/orchestration-vocabulary/contracts/governed-actions.md`. The connector library sends a proof that carries `action_id`; arbora answers `verify` with the approving principal and `spend` with the result of `begin`.

## Refusal codes

Arbora passes the engine codes through unchanged: `TRANSITION_REFUSED`, `GOVERNED_KIND_UNKNOWN`, `GOVERNED_SELF_APPROVAL`, `GOVERNED_APPROVER_NOT_AUTHORIZED`, `GOVERNED_DIGEST_MISMATCH`, `GOVERNED_ALREADY_SPENT`, `GOVERNED_EXPIRED`. The door keeps `POLICY_DENIED` and `UNAVAILABLE` of its own. Map from the codes this cutover deletes: `PLAN_CONSUMED` to `GOVERNED_ALREADY_SPENT`; `PLAN_EXPIRED` to `GOVERNED_EXPIRED`; `PLAN_MISMATCH` to `GOVERNED_DIGEST_MISMATCH`; `SELF_APPROVAL` to `GOVERNED_SELF_APPROVAL`; `APPROVAL_REQUIRED` for a missing approval to `GOVERNED_APPROVER_NOT_AUTHORIZED`.

## Authoritative types

The engine client types generated from the medulla method variants. The operation schemas of `arbora/api/ops/governed.py` (planned).

## Test vectors

The medulla file `conformance/governed-action-machine.json` (planned) and the served tests of `ARBORA-OPS-R997.1` and `ARBORA-OPS-R997.4`.
