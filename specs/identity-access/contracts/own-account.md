# Seam: whose account a connector call uses

Provider: scion-sdk SCION-CONNECTOR-CONTROL-R028.7
Consumer: arbora ARBORA-IDENTITY-R059.10
Provider: scion-sdk SCION-CONNECTOR-CONTROL-R028.7
Consumer: arbora ARBORA-IDENTITY-R059.11
Provider: scion-sdk SCION-CONNECTOR-CONTROL-R028.8
Consumer: arbora ARBORA-IDENTITY-R059.12

## Wire shape

The connector sends `team.knuckles/account` in the `_meta` of its tools and in its pack: `kind` (`shared`, `own` or `either`), `fields` (name, label, hint, secret) and `proof` (the read that says which account answered). Arbora sends the grant of one call as a `CredentialAccessBinding`. Owner and requester are the person the call is for. No value of a credential stands in an argument, an answer or a log.

## Refusal codes

The connector answers `ACCOUNT_REQUIRED` without a grant, `ACCOUNT_REFUSED` when the system behind refuses the credential, and `binding_mismatch` for a grant of another owner or connector. Arbora turns the first two into `INTERACTION_REQUIRED` with the address of the page that connects the account. Neither side tries another account.

## Authoritative types

The declaration of the connector is authoritative for the kind of account. `CredentialAccessBinding` of the SDK is authoritative for the grant. The account store of arbora is authoritative for the account and its state.

## Test vectors

`tests/identity/test_own_account_real_boot.py` (planned) holds two people with their own accounts and a third without one.
