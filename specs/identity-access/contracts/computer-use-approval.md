# Seam: approval and consent for computer use

Provider: arbora ARBORA-IDENTITY-R660.2
Consumer: systems-manager CONN-SYSTEMS-MANAGER-COMPUTER-USE-R003
Provider: arbora ARBORA-IDENTITY-R660.6
Consumer: systems-manager CONN-SYSTEMS-MANAGER-COMPUTER-USE-R013
Provider: arbora ARBORA-IDENTITY-R660.5
Consumer: meristem MERISTEM-RUN-R022.4
Provider: scion-sdk SCION-COMPUTER-USE-R001.1
Consumer: arbora ARBORA-IDENTITY-R660.5
Provider: scion-sdk SCION-COMPUTER-USE-R001.3
Consumer: arbora ARBORA-IDENTITY-R660.6

## Wire shape

The forwarded call carries the approval record that the connector guard reads. The record binds the tool, the request digest, the approver and the expiry. The connector asks for consent after it accepts the record.

## Refusal codes

`APPROVAL_REQUIRED`, `SELF_APPROVAL_REFUSED` and `COMPUTER_USE_TIER_INVALID` come from the door. The consent codes come from the connector.

## Authoritative types

The control lease of the engine is authoritative for the approval. `ConsentAnswer` of the SDK is authoritative for the consent.

## Test vectors

`tests/access/test_computer_use_approvals.py` (planned) holds one vector per target class and one per refusal.
