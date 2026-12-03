# Contract — shared connector capabilities the deployment relies on

Provider: scion-sdk SCION-CENTRALIZED-CAPABILITIES-R008
Provider: scion-sdk SCION-CENTRALIZED-CAPABILITIES-R009
Provider: scion-sdk SCION-CONNECTOR-CONTROL-R017.1
Consumer: arbora ARBORA-DEPLOY-R013.7

## Wire shape

- Secrets resolve through the vault by default and the trust bundle reaches every component through the shared connector capabilities of scion-sdk. Arbora configures them and implements none of them a second time.

## Refusal codes

- A missing secret or trust bundle is refused by the shared capability with its own code; Arbora serves it unchanged.

## Authoritative types

The secret reference and trust-bundle settings are scion-sdk types.

## Test vectors

`tests/deployment/` holds the vault-default and trust-bundle cases for `ARBORA-DEPLOY-R013.7`.
