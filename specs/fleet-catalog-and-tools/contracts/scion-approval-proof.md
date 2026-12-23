# Contract — the proof of an approval

Provider: arbora ARBORA-FLEET-R103
Consumer: scion-sdk SCION-CONNECTOR-CONTROL-R986

## Wire shape

The call carries the proof as JSON text in the metadata key `arbora/approval_ref`: `{ approval_id, tenant, connector, tool, digest, caller, expires_at, evidence }`. `digest` is the SDK's `call_digest` of the tool and its arguments. `caller` is who started the call.

The connector posts the same fields with its own `redemption_id` to `POST /ops/approvals.redeem`, with the token of its workload. The answer's `result` is `{ verdict, approval_id, redemption_id, approver, person, own_approval, sole_approver_in_person }`. `own_approval` is always present. The connector tries once.

## Refusal codes

- `UNAUTHENTICATED`: the token names no deployed connector.
- `APPROVAL_REQUIRED`: no open proof of this connector matches. The reason is not told.
- `UNAVAILABLE`: the keys of the issuer cannot be read.

## Authoritative types

`RedeemRequest` and `Redeemed` in `arbora/api/domain/fleet/approval_proof_models.py`.

## Test vectors

`tests/api/test_approval_redeem_route.py`.
