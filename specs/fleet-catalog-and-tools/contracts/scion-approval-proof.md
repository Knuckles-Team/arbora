# Contract — the proof of an approval

Provider: arbora ARBORA-FLEET-R103
Consumer: scion-sdk SCION-CONNECTOR-CONTROL-R986

## Wire shape

The call carries the proof as JSON text in the metadata key `arbora/approval_ref`: `{ approval_id, tenant, connector, tool, digest, caller, expires_at, evidence }`. `digest` is the SDK's `call_digest` of the tool and its arguments. `caller` is who started the call.

The connector posts the same fields with its own `redemption_id` to `POST /ops/approvals.redeem`, with the token of its workload. The answer's `result` is `{ verdict, approval_id, redemption_id, approver, person, own_approval, sole_approver_in_person }`. `own_approval` is always present. The connector tries once.

## A voucher instead of a proof

A connector that shares a key with arbora gets a voucher in the metadata key `arbora/approval_voucher`. The library of the connector makes and checks it: `issue_voucher` and `check_voucher` of SCION-CONNECTOR-CONTROL-R986.1. `connector` is the name of the registration. The connector knows it from its setting `CONNECTOR_APPROVAL_CONNECTOR`, which arbora sets for a process that it starts.

A refusal before the call began carries `stage: before_effect` in its error data. Arbora answers it with `CHILD_NOT_EXECUTED`.

The answer to a proof and the voucher carry `standing_approval`. It is true where arbora approved in the place of a person, and then `own_approval` and `sole_approver_in_person` are false. A connector refuses it with `approval_standing_not_accepted` or `approval_standing_moves_money`.

## Refusal codes

- `UNAUTHENTICATED`: the token names no deployed connector.
- `APPROVAL_REQUIRED`: no open proof of this connector matches. The reason is not told.
- `UNAVAILABLE`: the keys of the issuer cannot be read.

## Authoritative types

`RedeemRequest` and `Redeemed` in `arbora/api/domain/fleet/approval_proof_models.py`.

## Test vectors

`tests/api/test_approval_redeem_route.py`.
