# Contract — the sandbox scenario driver and its producer routes

Provider: arbora-city CITY-SOURCE-R011.1
Provider: scion-sdk SCION-CONNECTOR-CONTROL-R931.1
Provider: arbora ARBORA-OPS-R960
Provider: arbora ARBORA-OPS-R915.2
Provider: arbora ARBORA-OPS-R961
Provider: arbora ARBORA-OPS-R962
Consumer: arbora ARBORA-DEPLOY-R019.9
Consumer: overstory OVERSTORY-CITYHOST-R009

## Wire shape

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

## Refusal codes

- `SCENARIO_INVALID` with the JSON path, `SCENARIO_ROLE_ABSENT`, `SCENARIO_NOT_FOUND`.
- `SANDBOX_PRODUCER_UNAVAILABLE`: the door does not serve an operation the scenario needs, or an observer kind has no served producer. It refuses before the run moves.
- `SANDBOX_TRANSITION_REFUSED`: the run is not `Running`.

## Authoritative types

`ScenarioSchema` of arbora-city; `PRODUCER_ROUTES` in `arbora/deployment/sandbox_driver.py`.

## Test vectors

`tests/deployment/test_sandbox_driver.py`.
