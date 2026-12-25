# Contract — arbora-city: fixture fleet, route and scenarios

Provider: scion-sdk SCION-CONNECTOR-CONTROL-R931
Provider: scion-sdk SCION-CONNECTOR-CONTROL-R931.1
Provider: scion-sdk SCION-CONNECTOR-CONTROL-R932
Provider: arbora-city CITY-SOURCE-R011.1
Provider: overstory OVERSTORY-CITYHOST-R001
Provider: overstory OVERSTORY-CITYHOST-R001.1
Provider: overstory OVERSTORY-CITYHOST-R003
Provider: overstory OVERSTORY-CITYHOST-R006
Consumer: arbora ARBORA-DEPLOY-R019.7
Consumer: arbora ARBORA-DEPLOY-R019.8
Consumer: arbora ARBORA-DEPLOY-R019.9
Consumer: arbora ARBORA-DEPLOY-R019.14
Consumer: arbora ARBORA-DEPLOY-R019.17
Consumer: arbora ARBORA-DEPLOY-R022

## Wire shape

- Fixture fleet: `python -m scion_sdk.fixtures.fleet serve <role>` starts one connector in fixture mode on loopback; `fixture_events` returns `{ events: [{ ordinal, at_s, stream, entry }] }`; the descriptor reports `fixture_mode: true`.
- Base fleet: a released connector with its command, on loopback; its reply carries no `fixture_mode`. Health holds `fleet.origins`, a map from each connector to `fixture`, `base` or `remote`.
- Existing Arbora: `find` with `fleet.catalog.list` and `act` with `fleet.call` over its MCP door, in the shapes of release 0.1.11 and later; the answer of `fleet.call` is `{ value }` or the refusal envelope.
- Summary (`R019.22`): `up` prints one JSON line on standard output. Its fields are `address`, `serving`, `webui`, `city`, `fleet` (a list of names), `health`, `environment` and `principals`. A client uses `http://<serving>/mcp` and ends the run with `arbora-city down`. New fields can be added; these stay.
- Scenario: the document `{ version: 1, id, title, seed?, duration_s, steps: [{ at_s, stream, entry }] }` of arbora-city; the driver maps a role subject to the fixture connector that serves the role.
- City route: the host serves the city page at `/apps/city` (`OVERSTORY-CITYHOST-R001`), mounts the Arbora source (`R003`) and reaches Arbora through `POST /api/apps/city/invoke` (`R006`). arbora-city never sets the demo flag.

## Refusal codes

- The start adds `ARBORA_CITY_PACKAGES_REFUSED`, `ARBORA_CITY_PACKAGES_UNAVAILABLE` (printed, not a refusal), `ARBORA_CITY_BOUND_REFUSED`, `ARBORA_CITY_CONNECT_REFUSED`, `ARBORA_CITY_SIGN_IN_FAILED` and `ARBORA_CITY_CONNECTION_TRANSITION_REFUSED`.
- `SCENARIO_INVALID` (with the JSON path), `SCENARIO_ROLE_ABSENT`, `COVERAGE_GAP`, `fixture_not_found`, `fixture_events_invalid`.
- Arbora adds `ARBORA_CITY_ROUTE_UNAVAILABLE`, `ARBORA_CITY_FLEET_INCOMPLETE` and `ARBORA_CITY_CONNECTOR_NOT_FIXTURE`.

## Authoritative types

The scenario schema of arbora-city and `FixtureStore` of scion-sdk.

## Test vectors

`tests/deployment/test_arbora_city_driver.py` and `tests/deployment/test_arbora_city_fixture_fleet.py`.
