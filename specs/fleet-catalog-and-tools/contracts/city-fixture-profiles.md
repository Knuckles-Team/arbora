# Contract — one fixture profile per city role

Provider: scion-sdk SCION-CONNECTOR-CONTROL-R932
Provider: arbora-city CITY-MAPPING-R004.1
Consumer: arbora ARBORA-FLEET-R085.2

## Wire shape

The arbora-city fleet profile lists `{ role, server, profile, port }` per role of the arbora-city coverage manifest. `server` is `fixture-<role>` and `profile` names the bundled fixture profile of scion-sdk.

## Refusal codes

- `COVERAGE_GAP`: a manifest role has no entry.
- `ARBORA_CITY_FLEET_PROFILE_INVALID`: an entry names an unknown role, or repeats a role or port.

## Authoritative types

The coverage manifest of arbora-city and the profile loader in `arbora/deployment/arbora_city_fleet.py`.

## Test vectors

`tests/fleet/test_arbora_city_fleet_profile_roles.py`.
