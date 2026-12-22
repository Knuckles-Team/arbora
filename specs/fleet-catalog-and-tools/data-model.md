# Data model — ARBORA-FLEET

Arbora holds typed in-process models for the catalog and the fleet operations; the engine stores the durable records.

- `OpSpec` and its enums describe one registry operation; `Registry` carries the canonical serialization and `registry_digest`.
- `CatalogItem` (with `schema_fingerprint`), `FleetCatalog` and `CatalogGeneration` describe the filtered catalog; `ReadContext`, `ReadReceipt`, `ServerPage` and `ComponentPin` describe a catalog read.
- `OnboardingTrigger`, `PackSurfaceCounts` and `SourceApprovalDecision` describe an onboarding pass and its contract decisions; `ConnectContract` (planned) records resource digests.
- `WriteBackPreviewRequest`, `WriteBackPreview` and `WriteBackReceipt` describe write-back; `FeedEvent` describes a sanitized feed event; `WorkItemView` projects a work item.
- Planned models: `VersionedDefinition` and `DefinitionAdmissionReceipt`, `SkillAuditReport`, `WorkflowAdmissionRecord`, `CertificationBinding`, `WorkflowBinding`, `ProvisionRequest`, `ProvisionResult`, `FleetCapacityProof`, `IntegratedProvisionReceipt`, `JobLoadRequest`, `JobLoadResult`, `DomainPackRequest`, `DomainPackResult`, `CatalogDeltaReceipt`.

## PinRecord

Defined in `arbora/fleet/pin_store.py`. Fields: `tenant`, `principal`, `item_id`, `binding`, `pinned_at_ms`. The key is `tenant`, `principal` and `item_id`. The medulla store holds the durable copy.

## CoverageReport

Defined in `arbora/fleet/coverage.py`. Fields: `registered`, `covered`, `missing`, `zero_tools`, `ok`. Each `missing` entry holds a `server` and a `reason`.

Planned state machine types: `OnboardingState` (`arbora/fleet/onboarding_machine.py`), `CatalogState` (`arbora/fleet/catalog_machine.py`) and `DesiredStatus` (`arbora/control_plane/connectors/machine.py`). Each holds one state field. Each has an event enum, a `transition` function and a typed illegal-transition error.

## FleetServerRegistration

A generic engine node with id `fleet-server:<name>`. It holds `body_json` and a `revision` that every write compares and sets. Fields of the body: `name`, `kind` (`connector`, `pending` or `external`), `desired` (`enabled`, `disabled` or `removed`), `transport`, `url`, `command`, `args`, `env` (references only for sensitive names), `auth` (`kind`, `header`, `secret_ref`, `oauth_provider`), `allowed_private_hosts`, `approved` (definition digests, including `instructions:`), `effects`, `unattended`, `approved_by`, `refused` (names of seed inputs refused as literal secrets) and `revision`. The body never holds a secret value.

## FleetServerRegistrationEvent

One generic engine node per change: the action, the actor, the revision and the name. A removal keeps the event and writes a tombstone (`desired=removed`) on the registration.

## City planet records
## AgentCoverageReport

All records are shared engine key-value records in the namespace `city.planet` of the tenant. Types: `arbora/fleet/city_planet_models.py` (new).
| Record | Key | Fields | Row |
|---|---|---|---|
| WorldRecord | `world/<world_id>` | `owner`, `state`, `visibility`, `policy`, `free_build`, `player_fire`, `bodies`, `recipe_version`, `members`, `cuts` | `ARBORA-FLEET-R160.1` |
| PlanetGrant | `grant/<world_id>` | `grant_id`, `state`, `writer`, `actions`, `max_brush_m`, `edits_per_s`, `ends_at`, `owner`, `plan_digest`, `end_reason` | `ARBORA-FLEET-R160.4` |
| BrushApproval | `approval/<world_id>/<approval_id>` | `state`, `entry_digest`, `expires_at`, `spent_by` | `ARBORA-FLEET-R160.5` |
| Snapshot | `brick/<ref>/<brick_key>/<last_seq>` | `digest`, `bytes` | `ARBORA-FLEET-R160.3` |
| HistoryPage | `history/<ref>/<first_seq>` | `entries`, `expires_at` | `ARBORA-FLEET-R160.3` |
The log is the engine stream `city/<tenant>/<world_id>/<body_id>/<recipe_version>`. A message is one `EditEntry` with `grant_id` and, for a large brush, `approval_id`.
## State machine: planet-grant
The grant of `ARBORA-FLEET-R160.4`. The state is one field of the record.
| From | Event | To |
|---|---|---|
| Open | end | Ended |
| Open | world_changed | Ended |
| Open | replaced | Ended |
| Open | deadline | Expired |
Initial: `Open`, written when the confirmed plan runs.
Terminal: `Ended` and `Expired`.
Refusal: `PLANET_GRANT_STATE_ILLEGAL`.
Illegal pairs: every event in `Ended` and in `Expired`. A second `end` answers with the stored end and changes nothing.
## State machine: planet-approval
The approval of `ARBORA-FLEET-R160.5`.
| From | Event | To |
|---|---|---|
| Approved | spend | Spent |
| Approved | deadline | Expired |
Initial: `Approved`, written when the confirmed plan runs.
Terminal: `Spent` and `Expired`.
Refusal: `PLANET_APPROVAL_REQUIRED`.
Illegal pairs: every event in `Spent` and in `Expired`. A `spend` with the same batch key in `Spent` is a replay and passes.
## State machine: planet-world
The world of `ARBORA-FLEET-R160.6`.
| From | Event | To |
|---|---|---|
| Live | policy | Live |
| Live | recipe | Live |
| Live | restore | Live |
| Live | reset | Live |
| Live | delete | Deleted |
| Deleted | purge | Purged |
Initial: `Live`, written by `fleet.city.planet.world.create`.
Terminal: `Purged`: the record is gone.
Refusal: `PLANET_WORLD_STATE_ILLEGAL`, shown to a caller as `NOT_FOUND`.
Illegal pairs: `purge` in `Live`; `policy`, `recipe`, `restore`, `reset` and `delete` in `Deleted`; every event in `Purged`.
Per connector, in the census: `state` (`current`, `stale` or `absent`), `code` (null, or the reason for `absent`), `tools`, `covered`, `uncovered` (at most 50 names), `uncovered_total` and `sha256`. It is computed from the agent facts of the pack and never stored.
