# Seam: The description of an app

Seam between the app operations in this repository and the connector tool kit. Owner rows: `SCION-CONNECTOR-BUILDER-R065.3` and `SCION-CONNECTOR-BUILDER-R065.6`.

Provider: scion-sdk SCION-CONNECTOR-BUILDER-R065.3
Provider: scion-sdk SCION-CONNECTOR-BUILDER-R065.6
Consumer: arbora ARBORA-OPS-R861.11
Consumer: arbora ARBORA-OPS-R861.21

## Wire shape

One schema describes every app (`SCION-CONNECTOR-BUILDER-R065.3`). The tools of an app follow from its description (`SCION-CONNECTOR-BUILDER-R065.6`) and arbora serves them to an agent that a person lets join.

## Refusal codes

- `APP_DESCRIPTION_INVALID` for a description that the schema does not accept.

## Authoritative types

- The app schema of the connector tool kit.

## Test vectors

- `tests/api/test_apps_sessions.py` (planned).
