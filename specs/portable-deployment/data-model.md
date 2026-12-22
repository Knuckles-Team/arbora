# ARBORA-DEPLOY data model

## ComponentDeploymentChoice

Model in `arbora/deployment/component_choices.py` (new, `ARBORA-DEPLOY-R013.2`). It records the operator's decision for one component of the deployment manifest.

| Field | Type | Meaning |
|---|---|---|
| `component_id` | `str` | Component id from the deployment manifest. |
| `action` | `str` | `deploy` or `reuse`. |
| `endpoint_ref` | `str` or none | Reference to the endpoint of a reused component; required when `action` is `reuse`. |
| `profile` | `str` | Name of the target profile under `deploy/environments/`. |
| `confirmed` | `bool` | True once the operator confirmed the inventory. |

The canonical SHA-256 of the confirmed inventory is `choices_digest`. No credential is stored in any field.

## EngineEndpoint and EngineProbe

Types in `arbora/mcp_server/composition.py` (existing module, new types, `ARBORA-DEPLOY-R018.1` and `ARBORA-DEPLOY-R018.2`). `EngineEndpoint` holds `kind` (`unix` or `tcp`) and `address`; `parse_engine_endpoint` builds it. `EngineProbe` holds `state` (`running` or `absent`) from one engine `Health` call. The probe starts nothing.

## Engine lock record

The lock file `engine-<sha8>.lock` under the user runtime directory (existing, `arbora/deployment/engine_lock.py`, `ARBORA-DEPLOY-R600.5`) holds `pid`, `acquired_at` and an opaque 16-hex `transport_digest`. It holds no hostname and no path. The marker `engine-<sha8>.owner` holds the pid of the engine this process started.

## Plan digests

The operation `deploy.placement.plan` returns four digests that `deploy.placement.apply` must reproduce (`ARBORA-DEPLOY-R013.5`): `plan_digest` over the engine graph, `choices_digest` over the confirmed inventory, `config_digest` over the resolved configuration and `artifact_digest` over the selected artifact. The engine owns the decision and graph; Arbora stores none of them.

## Service endpoint entry

An endpoint entry is one item of a host `services` list in the host inventory (`ARBORA-DEPLOY-R604.1`). Its fields:

| Field | Type | Rule |
|---|---|---|
| `name` | string | Unique within its host |
| `kind` | string | Marks the entry as an endpoint entry, for example `embedder` |
| `state` | `EndpointState` | `planned`, `deploying`, `serving`, `draining` or `retired` |
| `state_since` | ISO date | Set by the writer on each edge |
| `role` | `EndpointRole`, optional | `primary` or `fallback`; needs `serving` |
| `endpoint` | URL, optional | Required while `serving`; absent once `retired` |

The ontology class is `arbora:ServiceEndpointMachine` in `arbora/ontology/state_machines.ttl` (`ARBORA-DEPLOY-R604.2`). A model profile refers to a role as `inventory://<kind>/<role>` (`ARBORA-DEPLOY-R604.5`).

## Rollout, host and expansion runs

A rollout, a host and a rebuild are a `ProvisionRun` (`ARBORA-DEPLOY-R605.3`) with the `kind` value `fleet`, `host` or `rebuild`. They add no machine. The run holds step ids, digests and receipts, and no credential, address or setting value.

| Type | Fields | Rule |
|---|---|---|
| `FleetRolloutPlan` | `selection`, `manifest_digest`, `entries[]`, `waves[]` | an entry is `create`, `update`, `unchanged` or `blocked` with a reason |
| `HostStep` | `id`, `kind`, `part`, `inverse`, `restart_needed` | the inverse is stored before the step runs |
| `DataSetReport` | `service`, `backup_digest`, `backup_age_s`, `outcome` | the outcome is `restored`, `empty_confirmed` or `no_backup` |
| `ExpansionRun` | `id`, `state`, `brief_digest`, `repository`, `version`, `image_digest`, `rollout_run` | written only by the machine below |

## State machine: expansion-run

`ARBORA-DEPLOY-R611.1` owns this machine in `arbora/api/domain/deployment/expansion.py` (new).

| From | Event | To |
|---|---|---|
| requested | overlap_found | covered |
| requested | brief_ready | awaiting_brief |
| awaiting_brief | brief_confirmed | building |
| awaiting_brief | cancel | cancelled |
| building | gates_passed | awaiting_release |
| building | gates_failed | awaiting_brief |
| building | cancel | cancelled |
| awaiting_release | release_seen | deploying |
| awaiting_release | cancel | cancelled |
| awaiting_release | expire | cancelled |
| awaiting_brief | expire | cancelled |
| deploying | onboarded | serving |
| deploying | rolled_back | failed |

Initial: requested.
Terminal: covered, serving, failed, cancelled.
Refusal: `EXPANSION_TRANSITION_ILLEGAL`; the event is not declared for the state, and the state does not change.
Illegal pairs: every pair that the table does not hold, for example requested with release_seen, building with onboarded, awaiting_release with gates_passed, deploying with cancel, and any event in covered, serving, failed or cancelled.
