# Contract — the city sandbox: fixture fleet, route and scenarios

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
Consumer: arbora ARBORA-DEPLOY-R022

## Wire shape

- Fixture fleet: `python -m scion_sdk.fixtures.fleet serve <role>` starts one connector in fixture mode on loopback; `fixture_events` returns `{ events: [{ ordinal, at_s, stream, entry }] }`; the descriptor reports `fixture_mode: true`.
- Scenario: the document `{ version: 1, id, title, seed?, duration_s, steps: [{ at_s, stream, entry }] }` of arbora-city; the driver maps a role subject to the fixture connector that serves the role.
- City route: the host serves the city page at `/apps/city` (`OVERSTORY-CITYHOST-R001`), mounts the Arbora source (`R003`) and reaches Arbora through `POST /api/apps/city/invoke` (`R006`). The sandbox never sets the demo flag.

## Refusal codes

- `SCENARIO_INVALID` (with the JSON path), `SCENARIO_ROLE_ABSENT`, `COVERAGE_GAP`, `fixture_not_found`, `fixture_events_invalid`.
- Arbora adds `SANDBOX_CITY_ROUTE_UNAVAILABLE`, `SANDBOX_FLEET_INCOMPLETE`, `SANDBOX_CONNECTOR_NOT_FIXTURE`, `SANDBOX_PRODUCER_UNAVAILABLE` and `SCENARIO_NOT_FOUND`. The driver routes are under [Scenario driver](#scenario-driver) below.

## Authoritative types

The scenario schema of arbora-city and `FixtureStore` of scion-sdk.

## Test vectors

`tests/deployment/test_sandbox_driver.py` and `tests/deployment/test_sandbox_fixture_fleet.py`.

## Scenario driver

Provider: arbora-city CITY-SOURCE-R011.1
Provider: scion-sdk SCION-CONNECTOR-CONTROL-R931.1
Provider: arbora ARBORA-OPS-R960
Provider: arbora ARBORA-OPS-R915.2
Provider: arbora ARBORA-OPS-R961
Provider: arbora ARBORA-OPS-R962
Consumer: arbora ARBORA-DEPLOY-R019.9
Consumer: overstory OVERSTORY-CITYHOST-R009

### Wire shape

- Input: one scenario document of the arbora-city format, `{ version: 1, id, title, seed?, duration_s, steps: [{ at_s, stream, entry }] }`. A bundled id resolves through the `./scenarios/*` export of the arbora-city `package.json`.
- The run state is the `SandboxRun` machine of `ARBORA-DEPLOY-R019.6`; `drive` needs `Running`, moves to `Driving` and returns to `Running`.
- A role subject `{ role }` resolves to the fixture server `fixture-<role>` that the running fleet serves.
- Every call goes through the sandbox MCP door at `mcp_url`. A `write` or `act` call previews first, then executes with the returned `plan_ref`.

| Stream | Producer row | Call |
|---|---|---|
| `events.list` | `ARBORA-OPS-R960` | `act messaging.alert` (entry kind `alert`) |
| `fleet.city.presence` | `ARBORA-OPS-R915.2` | `write fleet.city.presence.heartbeat` |
| `evolution.proposals.list` | `ARBORA-OPS-R962` | `act evolution.proposals.decide` |
| `inventory.machines.list` | `ARBORA-OPS-R961` | `act ingest.sources.sync` of the role's connector |
| `fleet.city.activity` | `ARBORA-DEPLOY-R019.8` | `act fleet.call` of the entry's tool on the role's connector |
| `runs.events`, `fleet.status`, `work.items.list`, `ingest.jobs.list`, `a2a.peer.list` | `SCION-CONNECTOR-CONTROL-R931.1` | `act fleet.call` of `fixture_events` on the role's connector |

### Refusal codes

- `SCENARIO_INVALID` with the JSON path, `SCENARIO_ROLE_ABSENT`, `SCENARIO_NOT_FOUND`.
- `SANDBOX_PRODUCER_UNAVAILABLE`: the door does not serve an operation the scenario needs, or an observer kind has no served producer. It refuses before the run moves.
- `SANDBOX_TRANSITION_REFUSED`: the run is not `Running`.

### Authoritative types

`ScenarioSchema` of arbora-city; `PRODUCER_ROUTES` in `arbora/deployment/sandbox_driver.py`.

### Test vectors

`tests/deployment/test_sandbox_driver.py`.
