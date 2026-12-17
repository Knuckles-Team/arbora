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
