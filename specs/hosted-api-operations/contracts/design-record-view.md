# The network design record read by a person

Seam between `ARBORA` and the repositories named below. The medulla side of the seam is `network-competency/contracts/design-record-view.md` in the medulla repository; this file is the arbora side and holds no second definition of the engine behaviour.

Provider: medulla MEDULLA-CQ-NETWORK-R001.1
Provider: medulla MEDULLA-CQ-NETWORK-R001.3
Provider: medulla MEDULLA-NETWORK-DESIGN-R001.9
Provider: overstory OVERSTORY-DECIDE-R013.1
Consumer: arbora ARBORA-OPS-R943

## Wire shape

- `ARBORA-OPS-R943`: `network.design.get` (verb ask, scope `reasoning:run`); the two approvals (verb act, effect WRITE, `Confirm.PLAN`, `Idempotency.KEY_REQUIRED`, `AuditClass.EVENT`). Each approval is a governed action; after `begin` arbora calls `RecordNetworkEvent` with its `action_id`. Wire change: yes (three operations).

## Refusal codes

- `DESIGN_RECORD_NOT_FOUND`: the engine holds no record for the machine in the caller tenant.
- `NETWORK_SCOPE_DENIED`: the caller lacks scope `reasoning:run`.
- `NO_CANDIDATE_FITS`: the record is Refused; the answer carries the excluding limits and the view shows them.
- `GOVERNED_DIGEST_MISMATCH`: the approved digest differs from the record candidate digest or the artifact digest.
- `GOVERNED_SELF_APPROVAL`: the approver is the proposer and is not the one active holder of the approver group with a second factor for this action, or acts for the proposer.
- `GOVERNED_SOLE_APPROVER_WAIT`: another person lost the approver group less than 24 hours ago.

## Authoritative types

- `ARBORA-OPS-R943`: `DesignGetParams` (`machine: str`); `DesignApproveParams` (`record_id: str`, `candidate_digest: str`); `DeployApproveParams` (`record_id: str`, `artifact_digest: str`, `machine: str`); the read answer is the engine body.

## Test vectors

- `tests/api/test_network_design_ops.py::test_the_view_parts_pass_through_and_each_approval_binds_its_digest`.
- The provider tests named in the medulla contract are the shared vectors; each side proves its calls against the same requests and refusal codes.
