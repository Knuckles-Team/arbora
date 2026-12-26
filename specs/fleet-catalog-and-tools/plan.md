# ARBORA-FLEET — Implementation plan

Governing spec: [spec.md](spec.md). Rows: [requirements.md](requirements.md).

## Summary

Delivery phase: P3

Rows `ARBORA-FLEET-R041.19` to `.21` serve P3, the fleet boundary. Row `ARBORA-FLEET-R052` and its children serve the competency proofs that scenario `ARBORA-ACCEPTANCE-R006.7` calls in P5.

This plan serves the rows of `ARBORA-FLEET` in requirements.md. It keeps the earlier design record under Phase 1. The north star and the delivery phase of the spec close the plan.

## Technical Context

- **Language/Version**: Python 3.14 (floor 3.12)
- **Primary Dependencies**: Named per row in requirements.md.
- **Storage**: The medulla engine. Arbora holds no durable store of its own.
- **Testing**: pytest. Each row names the test and the proof level that it needs.
- **Target Platform**: Linux hosts and CI runners
- **Project Type**: Service and command-line tools
- **Performance Goals**: N/A. A row states its own budget when it has one.
- **Constraints**: Public files stay neutral and portable. A row states any further limit.
- **Scale/Scope**: The rows of requirements.md.

## Constitution Check

- **I. One owner per concept**: No departure is recorded in this plan; the rows carry the proof.
- **II. Extend before you create**: No departure is recorded in this plan; the rows carry the proof.
- **III. Specs describe the current state only**: No departure is recorded in this plan; the rows carry the proof.
- **IV. Requirements are neutral and controlled**: No departure is recorded in this plan; the rows carry the proof.
- **V. Hard cutover, no legacy path**: No departure is recorded in this plan; the rows carry the proof.
- **VI. Names carry no version suffix**: No departure is recorded in this plan; the rows carry the proof.
- **VII. One engine, no second database, no sync**: No departure is recorded in this plan; the rows carry the proof.
- **VIII. Ask the graph, not a bespoke operation**: No departure is recorded in this plan; the rows carry the proof.
- **IX. Connectors depend on the SDK and are called through arbora**: No departure is recorded in this plan; the rows carry the proof.
- **X. Every ontology class rolls up to the core**: No departure is recorded in this plan; the rows carry the proof.
- **XI. Code stays small, simple and unduplicated**: No departure is recorded in this plan; the rows carry the proof.
- **XII. No ratchets and no suppressions**: No departure is recorded in this plan; the rows carry the proof.
- **XIII. Zero flakes**: No departure is recorded in this plan; the rows carry the proof.
- **XIV. Compile first, then review**: No departure is recorded in this plan; the rows carry the proof.
- **XV. Python 3.14 standard, 3.12 floor**: No departure is recorded in this plan; the rows carry the proof.
- **XVI. Install and deploy only from published releases**: No departure is recorded in this plan; the rows carry the proof.
- **XVII. Publish the gate's tool before the gate**: No departure is recorded in this plan; the rows carry the proof.
- **XVIII. Landed means reachable**: No departure is recorded in this plan; the rows carry the proof.
- **XIX. A tag push publishes, with no manual approval**: No departure is recorded in this plan; the rows carry the proof.
- **XX. Secrets are never traced or logged**: No departure is recorded in this plan; the rows carry the proof.
- **XXI. Public files stay portable and neutral**: No departure is recorded in this plan; the rows carry the proof.

## Project Structure

```text
specs/fleet-catalog-and-tools/        existing: spec.md, plan.md, requirements.md, tasks.md, test-spec.md
```

Code paths are named per row in requirements.md. This plan adds no path of its own.

## Phase 0: Research

The unknowns and their resolution are in [research.md](research.md). Open unknowns:

- Whether the generic `op` plus `params` path needs dedicated tools for some families. Resolution: the measured rule of `ARBORA-FLEET-R092.6`; no dedicated tool until the report lists a candidate.

## Phase 1: Design

### Existing wiring to reuse

| Existing seam | Role in this design | Change boundary |
|---|---|---|
| `arbora/fleet/catalog_reader.py` and `epistemic_adapter.py` | Typed fleet catalog reads and generated engine adapter | Extend one canonical item projection; preserve strict integrity failures |
| `arbora/fleet/multiplexer.py` | Child transport, session visibility, mounts, meta-tool registration | Make it a transport/session component. Route authority and effects through `invoke`. Remove default-open branches |
| `arbora/fleet/session_notifications.py` | Per-session list-change queue | Notify on load, unload, revocation, and generation change |
| `arbora/fleet/child_resilience.py` | Child health and reconnect | Include generation and health in status without granting authority |
| `arbora/mcp_server/{runtime,server,catalog_composition,composition}.py` | Served FastMCP instance and startup composition | Install the ten registry projections on the same event loop. Fail startup on incomplete attachment |
| `arbora/webui_host/mcp_delegation.py` | Host-to-MCP bridge | Route calls through the same registry/policy boundary |
| `arbora/deployment/doctor.py` | Local environment and policy diagnostics | Report policy off, unavailable, invalid config, and catalog digest mismatch |

Build on these seams; do not introduce a second catalog authority, child-call path, or policy decision point. `arbora/api/registry/` owns immutable operation metadata. `arbora/api/invoke/` owns validation, caller binding, exact scopes, policy, effects, execution, audit, and error mapping. `arbora/api/mcp/` projects intent and resident fleet tools. `arbora/fleet/gateway_ops.py` adapts catalog operations and creates native forwarders whose body delegates to `invoke("fleet.call", ...)`. The engine contract provides method schemas/scopes and durable event APIs; the SDK provides certified connector manifests and pack annotations.

### Data and generation model

```text
verified principal + policy revision
    -> authorized registry view + fleet catalog snapshot
    -> generation {id, digest, typed items, source versions}
    -> MCP / HTTP / A2A discovery and session mounts
    -> invoke(op, params, caller, surface)
    -> delegated child or engine under verified caller
```

Use frozen typed models for `OpSpec`, `CatalogItem`, `CatalogGeneration`, `ReloadReceipt`, `SessionLoad`, and `OpError`. `OpSpec` includes ID, verb, summary/examples, params/result schema, binding, caller and executor scopes, subject and effect. It also includes principal rule, confirmation, surfaces, idempotency, stability and audit class. Canonicalize sorted IDs and normalized schemas, then SHA256 the serialized form. Version and digest must appear in MCP instructions, HTTP registry response, and A2A card. A curated alias suppresses the generated engine op so one engine method has one public identity.

The catalog join uses the verified **runtime MCP server name** from the child session, plus its tenant and source identity. Package ID and transport key remain separate metadata. Reject duplicate runtime names or an ambiguous alias. A connector schema pin is the canonical digest of its real `tools/list` schema. A failed or empty probe cannot silently certify it. Validate body digests for skills, prompts, resources, and templates before a candidate generation is eligible.

### Request and authority flow

1. Surface adapter supplies a `VerifiedCaller` from authenticated MCP, HTTP, or A2A context; local/stdio creates an explicit scoped bootstrap principal.
2. Resolve a registered op, forbid extra fields and caller-asserted authority, and validate a typed schema.
3. Check principal kind and exact caller scopes. `mcp:discover`, `mcp:delegate`, item scopes, and domain scopes have no cross-class admin implication.
4. Evaluate narrowing-only Eunomia at discovery, load, and every call. Enabled and unreachable yields `POLICY_UNAVAILABLE`; disabled still runs scope and principal filtering.
5. For service-executed work, check the caller's subject-read authority before entering the service identity; verify the service grant allowlist. For caller-executed work, use the verified caller context directly.
6. Apply READ/WRITE/DESTRUCTIVE/ADMIN effect rules and preview/plan/console confirmation. Require idempotency keys for side effects that can retry.
7. Dispatch with the existing timeout and interactive priority. Append a minimal audit event. Map errors without changing engine error codes.

Discovery omits denied items. A privileged policy-debug response may identify the denying layer only with exact `mcp:admin` and an explicit request. Loaded native forwarders re-evaluate all checks on **each call**, even if a prior load succeeded. A scope or policy revision change removes visibility and queues notifications; a stale native call returns a stable denial.

### Reload state machine

| Phase | Required behavior |
|---|---|
| Snapshot | Read current active generation and source versions; acquire a single-writer generation token |
| Build | Fetch child catalog and bodies, certified pack entries, registry, and policy metadata off the serving path |
| Validate | Check schema/body digests, duplicates, deletion semantics, identity joins, scopes, and cross-surface projections |
| Prepare | Persist candidate and ordered delta events with one trace ID; do not expose candidate to readers |
| Publish | Atomically swap the active generation pointer after validation; each read sees one whole generation |
| Drain | Let calls pinned to the previous generation finish until a bounded deadline; cancel/return retryable outcome after it |
| Notify | Queue per-session tool/prompt/resource/skill list changes and durable ingestion events in source order |
| Reconcile | Replicas compare active ID/digest; lagging replicas remain last-known-good or report degraded, never assemble mixed generations |

On any build/validation/publish failure, retain the last-known-good active generation and record a typed failure receipt. Make no positive list-change claim. Deleted assets disappear only after a valid new generation publishes; stale loaded calls deny once deletion takes effect. A repeated reload of the same digest is idempotent and produces no duplicate ingestion. Every receipt carries prior/candidate/active IDs, digest, counts by kind, trace ID, status, and deadline.

### Sequence

1. Define registry and canonical digest; generate engine bindings from the packaged method/schema/scope contract and maintain explicit exclusions.
2. Add typed `invoke` and the fleet gateway adapter. Make existing child call sites delegate through it; prove no alternate path by static scan and tests.
3. Project six verbs, four resident fleet tools, typed discovery, generated clients, and API/A2A views. Use one filtered catalog and one resolver; remove legacy harvest and granular registration only after the replacement starts and serves.
4. Add strict policy modes, exact fleet scopes, session cap/expiry, native forwarders, notifications, and revocation handling.
5. Add candidate generation and reload state machine, durable delta receipts, replay, and multi-replica convergence checks.
6. Re-certify connectors against actual served schemas and wire pack annotations and write-back effect classes. Include feed sanitation, run admission and assembly model parsing.
7. Run the gate matrix and publish exact evidence for each slice's source commit and completed acceptance.

### Development environment

A contributor starts with this repository and its declared lockfiles, installs local dependencies, runs generated-contract checks and fixture tests, and starts a local MCP server with fake engine/child adapters and bundled policy. The test suite must not require private DNS, secrets, an existing tenant, or a live production service. Mark unavailable optional integration tests separately and use a provisionable container/local fixture for CI. Release acceptance adds a disposable two-replica arbora setup and synthetic connector; its setup commands and manifests belong in this repository.

### ARBORA-FLEET-R034 skill and workflow admission

Data flow: POST route (arbora/api/http/routes.py:127) → `invoke` (arbora/api/invoke/pipeline.py:810) → skill audit and workflow admission → `_confirmation_gate` → effect.

Types: `SkillAuditReport`, `WorkflowAdmissionRecord`. The policies attach before the confirmation gate. Failure behavior: a typed refusal naming the missing field or exceeded limit; nothing runs.

Reused: the `invoke` pipeline and the `OpError` path. New: both policies and models; the call site does not exist yet.

Decision: admit at the single pipeline boundary. Rejected alternative: audit at skill install only, which misses skills already present.

### OpenAPI operation schema preflight (2026-10-13)

The fleet's admitted `operation_*` aliases are individual actions over a domain tool. The consumer reads the SDK-published `openapi_schema` manifest and fragment templates. It uses the same child MCP session to invoke the alias. OAuth calls use their own fresh principal-bound session for both steps. The public SDK owns canonical reconstruction and digest validation. Arbora compares both reconstructed schemas with the selected admitted descriptor. Before dispatch, it checks the `action` field against the manifest operation.

Retain checks for exact delegate-scope, child generation, catalog epoch/revision, visibility and tool mapping. Apply them before every resource read and the final call. A changed admission, stale manifest, missing fragment or schema mismatch refuses without calling the alias. Disable automatic transient replay for schema-bound aliases because the domain-level annotation cannot reliably classify each operation's effect. Preflight is read-only and preserves the SDK/MCP confirmation path for the eventual call; it does not create approval or provider-effect evidence.

### Certified execution, provisioning and schema admission

These extensions define missing host contracts. Reachable today: no complete integrated path.
Existing helper coverage does not establish served acceptance.
Arbora owns admission, lifecycle and transport composition. EG owns decisions, skill identity, prompt semantics and aggregation.
AU executes approved model work. SDK owns tool schemas, connector transport and provisioner effects.
No host policy may widen an EG grant. Generated workflow text never grants authority.
The current intent projection remains authoritative; this extension adds no resident MCP tools.

#### Existing code and missing wiring

| Existing code | Reuse | Missing connection |
|---|---|---|
| arbora/api/http/routes.py:113 endpoint; arbora/api/mcp/verbs.py:377 dispatch_verb | Served adapters. | Certification and provisioning gates. |
| arbora/api/invoke/pipeline.py:810 invoke; :641 _confirmation_gate; :444 _dispatch | Authority, confirmation, effect journal and dispatch | Bind the full workflow snapshot before any effect |
| arbora/api/ops/agents.py:43 handle_agent; :97 operations | A2A delegation. | Provisioning and local-model orchestration. |
| arbora/api/ops/plans.py _admit_native_plan_run | Exact persisted run admission | Durable producer adapter and runtime allocation receipt |
| arbora/control_plane/runs/capacity.py:53 CapacityLedger | Bounded acquisition | Fleet measurement, budget reservation and release integration |
| arbora/fleet/catalog_items.py:208 compute_schema_fingerprint | Real served schema digest | Versioned nested definitions and compatibility gate |
| arbora/fleet/onboarding.py:236 FleetOnboarding.onboard | SDK capture, EG attestation and import | Independent ingested identity read and provisioned-agent consumption |

The current agents.run handler sends an A2A message; it does not prove VM allocation or certification.
Semantic content provisioning imports graph content; it is not a VM/container provisioner.
In-memory admission is a reference implementation, not durable fleet recovery evidence.
Extend these owners and inject their published ports; do not build another selector, store or aggregator.

```mermaid
sequenceDiagram
    participant Caller
    participant Host as Arbora invoke
    participant EG
    participant SDK
    participant Agent as AU agent
    Caller->>Host: authenticated run + idempotency key
    Host->>EG: resolve skill, workflow, policy and distribution
    EG-->>Host: bound decisions and versioned identities
    Host->>Host: certify dependencies, admit all tools, reserve capacity
    Host->>SDK: approved typed allocation
    SDK-->>Host: actual instance receipt
    Host->>Agent: admitted skill identity and model configuration
    Agent->>EG: durable result through published execution contract
    Host->>EG: apply existing aggregation to result receipts
    EG-->>Caller: governed result and provenance
```

#### Certification and workflow snapshot

A certification request binds tenant, skill ID/version/body digest, dependency DAG and declared tool schema digests.
It also binds model endpoint configuration revision, model identity, system prompt digest and certification policy revision.
The endpoint is a configured local model service. Fixture model requests must be observed through actual orchestration.
EG owns scoring, selection and acceptance decisions; AU performs model calls through its public orchestration contract.
Arbora admits atomic skills first, then composed skills in dependency order using current producer attestations.
Missing dependencies, cycles, stale certificates or changed model/prompt/schema bindings prevent composed execution.
Certificate validity is bounded by producer expiry, policy revision and all referenced artifact versions.
Cancellation preserves completed receipts but never certifies unfinished work.

The workflow snapshot includes tenant, verified caller, workflow ID/version, trusted declaration digest and policy/grant revision.
Each tool binding includes connector identity, tool identity, input/output schema digests, operation, resource scope and effect class.
Resolve the declaration from EG authority, not caller or model text. Compare every bound tool before the first call.
Admission intersects the trusted declaration with current caller grants and the existing narrowing policy.
An undeclared tool or broader resource scope refuses the whole initial admission with zero tool calls.
Before each later dispatch, revalidate snapshot revisions and revocation. A changed binding requires fresh admission.
A refusal after earlier completed calls stops future effects and reports those prior receipts; it does not claim rollback.
Certificates establish prerequisites, never caller authority.

#### Typed provisioning and measured capacity

ProvisionRequest contains tenant, run/work-item ID, decision reference, instance count and immutable image digest.
It includes OS, architecture, runtime class, provider target reference, CPU/memory/disk limits, network policy and deadline.
Secret references are opaque. The verified caller supplies authority; request fields cannot assert grants.
A budget binds maximum concurrent instances, aggregate resource units, elapsed time and provider cost ceiling.
Provider cost currency and estimation revision are mandatory when the provider charges money.
ProvisionResult contains request digest, allocation ID, actual instance IDs, image digest and observed runtime/OS.
Each instance reports admitted, allocating, running, completed, failed, unknown or released state with timestamps and receipt references.
A result cannot report running without runtime observation. Unknown outcomes require query/reconciliation before retry.

The following is the required certification matrix, not a claim of current availability.
Each row needs a disposable fixture with a pinned image digest and an approved SDK adapter version.
Only certified rows enter the runtime supported matrix; an empty matrix exposes no allocation capability.

| OS | Architecture | Runtime | Required fixture |
|---|---|---|---|
| Linux | x86_64 | local container | Disposable OCI container and real agent process |
| Linux | x86_64 | local VM | Disposable VM and real agent process |
| Linux | x86_64 | cloud VM | Disposable approved provider VM and real agent process |
| Windows | x86_64 | cloud VM | Disposable approved provider VM and real agent process |

Other tuples, mutable image tags, uncertified digests and unavailable adapters refuse before allocation.
Provider transport belongs to SDK; Arbora does not add provider clients.
Use the existing all-or-nothing capacity acquisition before dispatch. Do not silently reduce the requested instance count.
Release reserved capacity after observed cleanup; retain holds for unknown active resources until reconciliation.
Replay identity is tenant, run, operation and idempotency key, bound to the canonical request digest.
Identical retries return existing receipts; changed bodies return IDEMPOTENCY_CONFLICT before further allocation.
Provider allocation receipts fence duplicate effects. Retryable transport failures never imply that allocation did not happen.

The capacity proof requires at least 200 distinct actual running agent instances with overlapping lifetimes.
Hold a readiness barrier for thirty seconds after all 200 report ready, within the predeclared concurrency and cost budgets.
Record every start, completion, failure and cleanup plus peak concurrency and measured resource/cost consumption.
Read each durable returned result independently, then pass its receipt to the existing EG aggregation operator.
Bind aggregation to tenant, run, operator ID/version and ordered unique result receipts; preserve partial-result policy from EG.
Do not implement host voting, ranking or summarization as a substitute.
Cancellation, deadline and budget exhaustion stop additional allocations and preserve truthful partial results.
A local small run proves wiring only. Mocks, helper counters and extrapolation cannot prove hundreds-instance capacity.

#### Versioned nested definitions

VersionedDefinition contains producer, kind, stable ID, semantic version, schema version, schema/body digests and compatibility receipt.
Prompt sections are typed role, instructions, context, constraints and examples; tools carry nested input and output JSON schemas.
Require producer-declared types, required fields, array item schemas and explicit additional-property policy at each object boundary.
Bound schema bytes, depth and reference expansion through configuration; refuse cycles or unresolved external references.
Validate actual served definitions against their producer schemas before fingerprinting and candidate publication.
Identical version and digest is an idempotent no-op. Same version with different content is a conflict.
A minor update may add optional fields with defaults while preserving every existing consumer input and output contract.
Removing fields, adding required inputs, narrowing accepted values or changing types is breaking.
A major change requires explicit consumer re-admission; it never silently replaces a workflow's pinned definition.
EG owns prompt structure and evolution; SDK owns tool definition evolution and compatibility evidence.
Arbora consumes the published compatibility decision and rejects contradictions with its admitted schema snapshot.
Absent producer compatibility contracts return PRODUCER_UNAVAILABLE. Host parsing alone cannot close that producer gap.

#### Producer dependencies and integrated acceptance

| Producer | Required public contract | Host consumer and remaining gap |
|---|---|---|
| [EG typed packs](https://github.com/Knuckles-Team/medulla/tree/main/specs/typed-packs-and-catalog) | Attested skill/prompt identity and versioned content | R002/R027/R034 need version compatibility and certification binding |
| [EG specs](https://github.com/Knuckles-Team/medulla/tree/main/specs) | Distribution and aggregation. | R024 requires generated operation ID/version and result receipt schema before implementation. |
| [SDK connector control](https://github.com/Knuckles-Team/scion-sdk/tree/main/specs/SCION-CONNECTOR-CONTROL) | Certified tool schema, governed effects and provider transport | R002/R024 require compatibility evidence and typed allocation/reconciliation producer contracts |
| [AU specs](https://github.com/Knuckles-Team/meristem/tree/main/specs) | Approved orchestration, local model call and returned-result path | R024/R034 require producer wiring to certification and EG aggregation; no host replacement |

These dependencies are not implementation claims. Host definitions do not close missing producer clauses.
The integration fixture starts Arbora, the published EG service, an SDK connector, a provisioner and the configured local model.
In one served run, discover a domain skill, consume its distribution decision, provision an agent and observe its actual model/tool call.
Read the ingested skill identity independently from EG and compare it with the identity consumed by that agent.
Read the durable result and aggregation receipt through the public authority, not the orchestration response alone.
Repeat through MCP intent dispatch and REST with equivalent authorization and outcomes.
Exercise missing certification, denied tool, changed declaration, incompatible schema, unsupported platform, producer outage and cross-tenant substitution.
Assert refusal before each protected effect, replay without duplicate allocation, and explicit partial outcomes after interruption.
Every proof records exact host/producer revisions, fixture manifest, matrix row, timestamps, identities and redacted receipt digests.
No runtime acceptance was run for this definition change.

#### Complete parent decomposition

R019 retains its original policy contract in R019.2; R019.1 remains the workflow extension.
R021 retains exact scopes, stdio parity, unknown-tool denial and served middleware in R021.2.
R021.1 adds workflow binding without replacing those obligations.
R027 retains configured-server onboarding, idempotency, failure isolation, CLI and boot behavior in R027.7.
R027.1 through R027.6 add integrated provisioning acceptance alongside that original contract.
The parent requirement text and original acceptance remain unchanged.
All new residual children require full acceptance and bound evidence.
The coverage matrix in test-spec.md maps every original clause to its residual child and reusable test seam.


### Repository source-effect composition (R003.4 through R003.10)

#### Producer and original acceptance

Consume the [SDK governed write-back definition](https://github.com/Knuckles-Team/scion-sdk/tree/0c6c53dd63fe2a8f9b2ac3568b6d0e8f2c602734/specs/SCION-GOVERNED-WRITEBACK).
SCION-GOVERNED-WRITEBACK-R004.1 through R004.4 retain generic approval, replay, audit reservation and business-rule API obligations.
SDK R004.5 through R004.12 define RepositorySourceEffectIntent, RepositorySourceEffectRequest, RepositorySourceEffectReceipt and the real producer journey.
Reuse their schemas and digest functions when exported; do not copy the SDK implementation or change its approved field projection.
Missing exported contracts or an admitted runtime producer prevents activation, despite the merged definition.

Preserve every original R003 requirement and acceptance cell, plus all prior landing and test receipts.
R003.4 explicitly retains typed registry exposure, preview gating and correct writable-fleet behavior across restart and fault.
It includes every admitted writable profile. Repository acceptance alone cannot close that residual.
A fault must leave complete protocol state, including truthful uncertainty where an external effect is possible.
It must not fabricate rollback or erase a known effect to claim no partial protocol state.

#### Existing seams and actual gaps

| Source seam | Current evidence | Required connection |
|---|---|---|
| `arbora/api/ops/write_back.py:50 preview_write_back` | Pure preview; no provider mutation | Reuse its original contract and add the repository profile |
| `arbora/api/ops/write_back_models.py:99 commit_write_back` | Compares keys and returns applied=True; no provider call or durable readback | It cannot supply production effect evidence |
| `arbora/api/ops/registry_factory.py:16 get_registry` | Does not compose the write_back module | Register the existing preview/commit IDs with typed models and real bindings |
| `arbora/api/http/routes.py:113 endpoint` | Calls invoke at line 127; separates plan and idempotency headers | Serve the same repository projection as MCP |
| `arbora/api/mcp/verbs.py:259 _invoke_and_render` | Passes parameters and separate plan/key arguments to shared invoke | Use the existing intent surface, not another native tool |
| `arbora/api/invoke/pipeline.py:810 invoke` | Validates, authorizes, confirms, reserves and dispatches | Compose the qualified connector and durable replay boundary |
| `arbora/api/invoke/plan.py:50 bind_plan` | Binds operation, parameter digest, caller, tenant, policy and registry | Bind the commit operation and complete repository parameters |

The named acceptance tests do not exist at the inspected main revision.
They are `tests/api/test_write_back_ops.py` and `tests/fleet/test_write_back_restart.py`.
Their existing requirement rows remain obligations. Helper tests and historical receipts do not establish their served acceptance.
No current production repository tool ID or qualified write-back binding is asserted here.
Implementation evidence must name the admitted connector operation, schema revision and actual production composition before activation.

#### Closed repository profile

For this profile, the existing operations remain `fleet.write_back.preview` and `fleet.write_back.commit`.
Keep original generic request/result variants and their acceptance; do not reinterpret arbitrary generic change dictionaries as repository authority.
Add the proposed Arbora wrapper `RepositoryWriteBackParams` with exactly these members:

| Member | Meaning |
|---|---|
| profile | Literal `repository_source_effect_v1` |
| request | Complete SDK RepositorySourceEffectRequest, with its generated change_set and exact intent |
| connector_binding_digest | Digest identifying the trusted admitted connector binding used by this request |

Call this complete object P. Both operations use the same P without field removal, normalization or executor-added business defaults.
Use existing `params_digest(P)` for the Arbora parameter binding. Preserve the SDK's separate canonical change-set and patch digest functions.
Require `request.intent == durable.desired_patch["repository_effect"]` with the SDK's sole-field patch, scope and provenance constraints.
Compare the submitted change_set against the authoritative generated record. Embedded actor and approval fields are claims to validate, never grants.
Compare tenant and actor with the verified caller and existing delegated authority. No caller-selected endpoint, credential or executor is admitted.
Require the request's connector, source instance, repository, target, path, base, payload, mode and adapter contract to match trusted bindings.
Extra fields, invalid profiles and mismatched digests refuse before dispatch.

The connector_binding_digest identifies existing trusted configuration and admitted catalog metadata, not a new configuration or permission store.
Compute it with params_digest over a closed object containing exactly these keys:

- schema_version (integer 1), connector_id, source_instance_id and repository_id;
- operation_id, input_schema_digest, output_schema_digest and adapter_contract_digest;
- configuration_revision and executor;
- caller_scopes, executor_scopes and subject.

Identity, revision and digest values are nonempty strings from trusted admitted metadata. Executor uses the existing registered enum value.
Both scope fields are sorted unique string arrays from the existing operation authority, never user-selected grants.
Subject is the registered subject projection with exactly source and path; path is null only when the registered mapping permits.
configuration_revision identifies the exact trusted source configuration, including allowed repository targets and paths.
A material scope or routing change must change that revision before this binding is usable.
If the configured authority cannot supply a stable revision, admission remains unavailable; Arbora cannot invent allowed paths.
Never include credentials or credential values. Tests must pin the exact closed projection and canonical ordering.
Read that binding from existing trusted configuration, compare its digest and revalidate its revision before a new effect.
A client presenting the digest cannot grant permission. Any material change requires a new preview and confirmation.

`RepositoryWriteBackPreview` contains profile, request_digest, change_set_digest, idempotency_key and observation.
The profile is unchanged; request_digest equals params_digest(P); observation is the SDK DryRunObservation from the actual admitted connector.
The other fields equal the canonical SDK request. The preview reports exact target, path, base, byte digests, sizes and mode.
It performs no provider mutation and asserts no approval or applied effect.

`RepositoryWriteBackResult` contains profile, request_digest, receipt and receipt_digest.
Receipt is the unmodified SDK RepositorySourceEffectReceipt; receipt_digest uses the SDK receipt algorithm.
Validate its complete identity, change-set, approval, audit, base, actual revision and readback bindings against the approved request.
Its actual revision and readback facts must come from SDK producer evidence, never a Arbora echo or helper flag.
A successful result requires the SDK durable attempt and readback contract. Return existing OpError envelopes for refusal or uncertainty.
These Arbora wrapper names are proposed contracts, not claims of existing exports.

#### Shared invocation, trusted routing and confirmation

Reference [ARBORA-OPS-R009](../hosted-api-operations/requirements.md) for the existing pipeline; do not edit that owner or duplicate its authority.
Both registered operations use the same trusted binding and existing executor/fleet gateway composition.
Use the admitted operation's published exact scopes, principal rules and subject mapping; invent no new scope or broad-admin substitute.
Preserve surface checks, current caller validation, narrowing policy and subject-read checks before service execution.
Preserve console step-up and fresh authentication wherever existing effect/principal rules require them.
Keep every SDK call inside the admitted connector boundary. Arbora never writes repository files or calls a provider API directly.
A raw child-tool bypass, missing service binding or unsupported producer returns a typed refusal with no provider mutation.

HTTP sends P as the complete JSON body to the existing generic operation route.
Use `Idempotency-Key` for the canonical SDK effect key and `Arbora-Plan-Ref` for an existing confirmation reference.
MCP sends the same P through the existing intent operation, with separate idempotency_key and plan_ref parameters.
No new HTTP envelope or resident MCP tool is required. Both surfaces must reject conflicting body/header/argument bindings.
The SDK effect key remains request.change_set.idempotency_key; require the caller's outer key to match it.
The shared pipeline may use a plan-prefixed internal dispatch key. Never overwrite the SDK effect key with that internal key.

A successful `fleet.write_back.preview` invokes SDK dry_run against the durable change set and immutable base.
The producer's approval must bind the exact canonical change set; a host preview cannot create that approval.
Preparation of `fleet.write_back.commit` without plan_ref invokes the existing confirmation path for the same P.
The resulting lease binds the COMMIT operation ID. A lease for the preview operation must never authorize commit.
Commit preparation performs SDK dry_run again for identical P before issuing its lease.
Validate the exact preview and trusted connector association through the existing composition before a new effect.
A helper's matching key alone does not prove preview, approval or current scope.

After explicit confirmation and required step-up, submit the identical P with the commit lease and original SDK effect key.
Validate SDK approval, contract pin, expiry and exact request bindings; preserve both Arbora and SDK audit reservations before mutation.
Do not modify P to insert confirmation metadata, regenerate the SDK effect key or replace recorded approval with a plan reference.
The provider must enforce the SDK conditional base and file-state constraints at effect time.
A new base, path, payload, mode, actor, policy, registry or trusted binding requires fresh preparation and applicable approval.

The existing pipeline refuses confirmed effects without qualified external replay support in its services composition.
Compose the existing qualified coordinator with SDK durable recovery; adding the operation name to a set is not qualification.
Evidence must show the coordinator handles plan consumption, SDK effect identity, durable completion and uncertain outcomes together.
Until that binding exists, preserve the current unavailable refusal. Do not add a Arbora approval, confirmation or effect database.

#### Receipt, restart and refusal boundaries

SDK R004.8 supplies provider conditional mutation. R004.9 and R004.10 supply durable receipt and independent immutable-revision readback.
R004.11 and the generic R004.2 supply reconciliation and identical durable replay; R004.12 supplies the served producer path.
Arbora projects this evidence and keeps its own existing audit references joined to the request and producer receipt digests.
No additional provider mutation or ingestion hydration may substitute for missing receipt evidence.
A mismatch after a possible effect returns an indeterminate outcome and retains known references. It never claims zero effects or rollback.

On duplicate submission, revalidate current caller authority before returning the original proven receipt.
On restart, recover the original request/effect association through the existing durable authorities before attempting any provider mutation.
A consumed lease proves neither success nor no-effect. A timeout or missing durable append cannot justify repeating the SDK apply call.
Require causal provider reconciliation through SDK. Identical current bytes from another writer do not prove this request caused an effect.
Only authoritative no-effect allows another conditional attempt, with current authorization and the still-approved base and payload.
Changed intent requires a new preview and approval; unresolved outcomes remain unavailable for reapply.

Test every requirement through the real HTTP and MCP composition with durable graph and connector processes.
Record exact producer/consumer revisions, admitted operation and schema, request/receipt digests, actual revision and independent read observations.
Exclude credentials and raw payloads from public evidence. No external derivation or runtime completion is claimed.
EG consumer reference changes wait for this producer definition to merge. AU model dispatch remains a separate dependency.

The source validation environment resolves MCP >=2.3,<3 with the landed SDK. The root development override pins EG to the Arbora-compatible revision 70037e8a400c7b32b1222623bb05bbfaf55deab8, resolving the AU path and SDK Git conflict. Source-only Python checks do not establish native EG kernel acceptance. Read-only calls without a schema disclosure may retry once on a recovered generation only after existing admission and catalog checks. Schema-bound aliases retain their original generation and never replay automatically.

### Additional owner requirements

- `ARBORA-FLEET-R024.10`: Plan the owner work and dependencies defined in requirements.md.
- `ARBORA-FLEET-R024.11`: Plan the owner work and dependencies defined in requirements.md.
- `ARBORA-FLEET-R002.9`: Plan the owner work and dependencies defined in requirements.md.
- `ARBORA-FLEET-R034.13`: Plan the owner work and dependencies defined in requirements.md.
- `ARBORA-FLEET-R034.14`: Plan the owner work and dependencies defined in requirements.md.

#### 2026-10-16 — Separate deterministic and natural-language queries

`query.uql` remains deterministic under `query:unified`; `query.nl` is the authorized resolver fallback under `query:nl`. The latter binds its inner graph from the verified caller and preserves provider planner-unavailable refusals. No scope is automatically granted. Remaining SQL, search, indexes and analytics acceptance under R018.2 remains deferred.

### ARBORA-FLEET-R036 — connect-time contract handshake

References: [MEDULLA-TYPED-PACKS-R103](https://github.com/Knuckles-Team/medulla/blob/main/specs/typed-packs-and-catalog/spec.md), [MEDULLA-TYPED-PACKS-R104](https://github.com/Knuckles-Team/medulla/blob/main/specs/typed-packs-and-catalog/spec.md), [SCION-CONNECTOR-CONTROL-R068](https://github.com/Knuckles-Team/scion-sdk/blob/main/specs/SCION-CONNECTOR-CONTROL/spec.md)

Call path: multiplexer client connect or `list_changed` -> `onboard` (`arbora/fleet/onboarding.py:236`) -> `capture` (line 254) -> digest compare -> engine `ImportOntology` and seed import -> existing `import_attested_pack` for the pack head.

The engine validates and stores. arbora compares digests and forwards. arbora holds no SHACL rule and no mapping rule.

Budget: one onboarding pass per connector per 2 s window; resources of 8 MiB or less. These are starting defaults. A measurement on this platform replaces them.

### ARBORA-FLEET-R037 — job-scoped lazy tool loading

References: [MEDULLA-DECISION-ENGINE-R176](https://github.com/Knuckles-Team/medulla/blob/main/specs/decision-engine/spec.md), [MEDULLA-DECISION-ENGINE-R177](https://github.com/Knuckles-Team/medulla/blob/main/specs/decision-engine/spec.md)

Call path: harness -> `find` verb (`verbs.py:18`) -> `find_tools` (`multiplexer_ops.py:150`) -> engine `Decide` load set -> `load_tools` (`multiplexer_ops.py:245`) -> `tools/list_changed` to the caller.

The engine chooses. arbora applies the answer within the session cap of `ARBORA-FLEET-R018`. Skills arrive as engine queries (`MEDULLA-DECISION-ENGINE-R177`), not as static instruction text.

### ARBORA-FLEET-R038 — protocol roles

| Protocol and role | Owner | What it does | Existing spec |
|---|---|---|---|
| MCP serving, platform | arbora | Harnesses call arbora as an MCP server: the intent tools and job-scoped lazy loading | `ARBORA-FLEET-R029`, `ARBORA-FLEET-R037` |
| MCP serving, connector | SDK | Each connector is an MCP server through the SDK `[mcp]` extra, with server scaffolding and the served security profile | `SCION-CONNECTOR-CONTROL-R014.17` |
| MCP consuming, platform | arbora | The multiplexer is an MCP client of every connector: the connect-time contract path | `ARBORA-FLEET-R036` |
| MCP consuming, connector | SDK | A connector wraps an external MCP server as a data source | `SCION-CONNECTOR-CONTROL-R040`, `SCION-CONNECTOR-CONTROL-R069` |
| A2A serving | arbora | Agents call the platform over A2A | `ARBORA-A2A` |
| A2A consuming | SDK | A connector treats an external agent as a data source | `SCION-CONNECTOR-CONTROL-R041`, `SCION-CONNECTOR-CONTROL-R069` |

The harness reaches other agents only through arbora. Engine planning over the consuming roles is `MEDULLA-FEDERATED-QUERY-R073.2`.

### WebUI bridge discovery and preload integration (R015/R029)

WebUI startup already injects the one browser-control service. Bind its owner loop at startup, before a browser connects, and expose read-only `browser.discover` through the existing `find` intent tool. The fleet agent already preloads `find` and `act`; do not copy browser-local tools into another client catalog. Bind the browser operation adapter in the served invocation services. Discovery distinguishes an unavailable bridge from an available bridge without caller-owned attended registrations. Every listed registration reuses existing owner, tenant, live-session, attended-arm and registration checks. Discovery grants no lease and performs no action. Explicit no-auth serving retains its existing identity contract; it does not invent authenticated browser sessions.

This source batch does not widen the human-only browser execution operations to MCP or delegation. Agent execution authority, served installed-provider acceptance remain open. The default WebUI profile `webui-assistant` now selects the same governed `find`/`act` toolset as the fleet profile at the existing A2A run boundary. This changes requested tool inventory only; the existing executor receives the original admitted session. Other profiles retain their existing inventory.

#### R015 native run identity during attended cancellation

Native A2A task identifiers may differ from the dispatched run identifier.
After authorizing the WorkItem, cancellation revokes its canonical a2a_run_id.
Legacy tasks retain their task identifier as the run identifier.
Both new cancellation and already-cancelled replay withdraw the same live origin.
The native task identifier must not leave a pending attended proposal live.

#### R015 native node-label producer mapping

ServedEngine writes the public engine's node_type label property.
Keep the existing type property for consumers that read it as ordinary metadata.
Native read-by-label and ActionPolicy ledger readback must verify the mapping.
Existing type-only records are not rewritten or treated as labeled receipts.
Historical data repair requires separate migration review and evidence.

#### R015 served browser authority composition

Browser state uses the served process's existing public EG client pool.
It requires the current caller's GraphSession for every read and mutation.
It never falls back to process authority or a private engine implementation.
Use public node create/CAS and atomic batch operations for existing browser records.
Keep WorkItem effects on the existing served WorkItem namespace.
Factory installation is not attended admission or browser execution acceptance.

Channel retirement must stop on terminal caller-authority loss.
Disconnect still closes and removes the local channel before durable cleanup.
An expired or unavailable caller session cannot authorize a cleanup retry.
Report that refusal to the caller, and leave durable retirement unresolved.
Do not borrow process authority or claim that durable records were retired.
Transient storage failures retain the existing retry behavior.

#### R015 unqualified historical policy accounting

Type-only ActionDecision candidates are not trusted ledger entries.
When such candidates exist for the requested action kind, accounting is unavailable.
Existing rate-limit and blast-radius checks then refuse to infer unused budget.
No old record is promoted, rewritten or migrated by this guard.
The refusal lasts until a separate reviewed historical-data repair removes the ambiguity.
That repair is data migration `0001-action-decision-node-type-label` (`ARBORA-HOST-R033.2`), approved 2026-10-29. The refusal names the unlabeled row count (`ARBORA-FLEET-R015.3`).
Kinds without such candidates retain the normal labeled ledger path.

### Production CLI diagnostic streams

The synchronous production CLI reserves stdout for its single JSON report. Configuration and operation diagnostics go to stderr while the operation runs; stdout is restored before success or opaque failure output. This boundary does not redirect prebound descriptors or background work after the CLI operation returns.

R027.7.1 is the bounded CLI stream repair. R027.7.2 retains the original onboarding acceptance matrix; the parent remains open until it is qualified.

### Medulla companion rows (2026-10-28)

- `ARBORA-FLEET-R052`: Plan the Arbora-owned part and its link to the Medulla row in requirements.md.
- `ARBORA-FLEET-R052.1`: Plan the Arbora-owned part and its link to the Medulla row in requirements.md.
- `ARBORA-FLEET-R052.2`: Plan the Arbora-owned part and its link to the Medulla row in requirements.md.
- `ARBORA-FLEET-R052.3`: Plan the Arbora-owned part and its link to the Medulla row in requirements.md.
- `ARBORA-FLEET-R052.4`: Plan the Arbora-owned part and its link to the Medulla row in requirements.md.
- `ARBORA-FLEET-R052.4.1`: Plan the Arbora-owned part and its link to the Medulla row in requirements.md.
- `ARBORA-FLEET-R052.4.2`: Plan the Arbora-owned part and its link to the Medulla row in requirements.md.
- `ARBORA-FLEET-R052.4.3`: Plan the Arbora-owned part and its link to the Medulla row in requirements.md.
- `ARBORA-FLEET-R052.4.4`: Plan the Arbora-owned part and its link to the Medulla row in requirements.md.
- `ARBORA-FLEET-R052.4.5`: Plan the Arbora-owned part and its link to the Medulla row in requirements.md.
- `ARBORA-FLEET-R052.4.6`: Plan the Arbora-owned part and its link to the Medulla row in requirements.md.
- `ARBORA-FLEET-R053`: Reuse the `fleet.catalog.search` schema and annotations to pick each probe and the served `fleet.call` op to run it. The first run was a manual census of every served connector through `fleet.call`. Schedule it as a k8s CronJob beside the arbora deployment and route transitions to the existing alerting path. No new store: rows go to the existing fleet health evidence (`ARBORA-FLEET-R024.750`).
- `ARBORA-FLEET-R045`: Plan the Arbora-owned part and its link to the Medulla row in requirements.md.
- `ARBORA-FLEET-R034.15`: Plan the Arbora-owned part and its link to the Medulla row in requirements.md.

### Ranking is asked of medulla (ARBORA-FLEET-R083)

Pre-untangled design for these rows, one line per answer.

- Owner. Medulla owns the order (a choice). Arbora owns the port, the fallback floor and the call sites. The SDK owns the client call.
- Cohesion. Every scorer that ranks a capability sits in one floor module; call sites differ only by the question id.
- Dependency direction. Call sites depend on `arbora/fleet/ranking.py`, which depends on the SDK client. Nothing in `core` imports it.
- Interface depth. One method, `rank(question_id, query, candidates)`. The floor and the medulla call are hidden behind it.
- Special cases. None. A tool, a skill, an action and an operation take the same call with a different question id.
- State. A ranking call has no lifecycle. Availability is the answer source (`medulla` or `floor`), reported per response.
- Environment. None. The knob `fleet.rank.max_candidates` is configuration of this feature.

Question ids (medulla catalog entries of kind `Rank`): `catalog.tool_rank`, `catalog.skill_rank`, `catalog.operation_rank`, `catalog.catalog_item_rank`, `catalog.intent_action_rank`. The request never carries a score, a rank or a threshold.

### Sandbox fleet profile (ARBORA-FLEET-R085)

Without credentials the catalog holds only Arbora's own 45 items: 29 prompts, 15 skills, 1 resource and no connectors. A sandbox fleet profile declares a closed set of connectors that run locally from fixture data. `onboard-fleet` takes its endpoint set from the profile when the sandbox is active. The report lists each connector. The exit code fails only for a connector of the declared set. The connector SDK owns the fixture-serving mode. No SDK row for it exists yet. File that row before implementation.

- **Owner.** Arbora owns the profile file and the onboarding report. The connector SDK owns the fixture-serving mode.
- **Cohesion.** One loader reads the profile. One report function sets the exit status.
- **Dependency direction.** `onboard-fleet` calls the loader. The loader imports no fleet runtime module.
- **Interface depth.** One typed profile and one flag. Internals stay private.
- **Special cases.** None. A connector name is data in the profile, never a branch.
- **State.** The profile is read-only data. No new persisted field exists.
- **Environment.** The sandbox selects the profile. A production profile never reads it.

### First-try usability of the intent door (`ARBORA-FLEET-R092` to `R094`)

Delivery order: the usability rows `R092.1` to `R092.5` first, because the suite then measures the improved surface; the suite and the harness (`R093`, `R094`) second; the release gate `PIPE-GATES-R107` last. `R092.6` is a decision rule over two recorded reports, so it lands with the report builder. Task order in `tasks.md` follows the same sequence.


Usability: one pure example generator over the registry `OpSpec` (`arbora/api/mcp/examples.py`) feeds `find`, refusal details and the intent candidates. The preview model gains one `resubmit` field built from the sealed plan. Descriptions move to one data module that the listing test reads.

Suite: data files under `evals/mcp-first-try/` and one loader. The coverage check diffs registry families against task families, so a new operation without a task fails the unit gate.

Harness: profile, MCP client loop, scorer, recorder, replayer and report builder in `arbora/evals/`, with the run state machine beside them. The scorer is pure, so replay and run share it.

Seams: the report wire shape is the contract `contracts/first-try-report.md`. Depends across repositories: `ARBORA-DEPLOY-R019` (sandbox), `ARBORA-FLEET-R085` (fixture fleet), `PIPE-GATES-R107`.

Threshold and decision rule: recorded in `research.md`.

## Phase 2: Task approach

tasks.md carries one numbered task line for each active row. Tasks run producer first. A task marked `[P]` may run in parallel with its neighbours.

## Complexity Tracking

none

## Build contract

Each row names its test. The repository pre-commit and pre-push hooks and the pull request gates apply. No row may use a suppression or a ratchet.

## Production caller chain

Each row names its entry point and caller chain in its own text. This plan adds no separate chain.

### North star

Every connector that connects through arbora onboards itself. Its ontology extends the core ontology. Its prompts become system-prompt candidates. Its skills, tools and resources appear as virtual graph entries in the engine. The exit gate is competency questions. The ontology answers how to execute a task and produces cross-source reports from connector virtual graphs. One engine, medulla, holds all facts. There is no second database and no sync. External stores are virtual-graph sources reached through connectors.

### Phase placement notes

Onboarding failure modes found in validation: a pack that commits but fails projection, a pass that outlives its graph authority, and a catalog attest key that ignores the published component state. Each is a typed, visible outcome. None may leave a connector silently absent from the catalog.

### ARBORA-FLEET-R059 — pinned loads

Call path: `manage` verb (`arbora/api/mcp/verbs.py:317`) -> `fleet.tools.pin` (`arbora/api/ops/fleet.py:143`) -> `MultiplexerOps.pin` -> `SessionLoads.pin` (`arbora/fleet/session_loads.py:46`) and `PinStore.put`. At session start, `visible_names` (`arbora/api/mcp/registration.py:111`) -> `MultiplexerOps.restore_pins` -> `PinStore.list` -> `_resolve_loadable_items` -> `SessionLoads.load`.

Storage decision: the session key is `tenant:principal` (`arbora/mcp_server/fleet_composition.py:135`), so session state is already per principal but lives in process memory. Control leases expire and the WebUI repository is in memory. Pins therefore use the medulla store through the engine client of `arbora/mcp_server/served_invocation.py:678`, with a new medulla-owned per-principal record kind. That record kind needs a row in the medulla specs before `ARBORA-FLEET-R059.3` can land.

Budget: `FLEET_PINNED_CAP` starts at 32 per principal, range 1..128. Pinned items also count toward the session cap of 64. A measurement on this platform replaces the starting value.

Policy: a pin never widens authority. Restore re-checks scopes and policy on every session start, and a failed check suspends the pin without deleting it.

### ARBORA-FLEET-R061 — connector group load

Call path: `load_tools` and `unload_tools` (`arbora/api/ops/fleet.py:143`) -> `MultiplexerOps` -> `SessionLoads` (`arbora/fleet/session_loads.py`). The group comes from the tool metadata key `scion/upstream`, which the connector SDK sets for each proxied tool (`SCION-CONNECTOR-CONTROL-R914.5`).

Gap check, 2026-11: `ARBORA-FLEET-R059` pins items and `ARBORA-FLEET-R060` covers every registered connector, so a facade that proxies eleven applications registers once and passes the coverage gate. Neither row lets a caller load or unload one application of that facade. An unload by server would drop the whole facade. This row closes that gap with a group selector and adds no new store.

### ARBORA-FLEET-R060 — fleet coverage gate

Call path: `fleet.status` (`arbora/api/ops/fleet.py:143`) -> `MultiplexerOps.status` (`arbora/fleet/multiplexer_ops.py:215`) -> `check_fleet_coverage` (`arbora/fleet/coverage.py`). The operator command `arbora-production-ops check-fleet-coverage` (`arbora/deployment/production_ops.py:480`) runs the same function.

Registry decision: the org registry is the `connectors` group of `workspace.yml`, read through `platform_config_file("workspace.yml")` (`arbora/core/settings.py:64`). The deployed MCP config says what arbora mounts. The manifest says what must be mounted. The gate compares the two. Some repo names differ from their MCP server keys, so each such registry entry needs an `mcp_server` field. The registry owner adds those fields before the gate can pass.

Tool counts come from admitted catalog items, not from mounted tools, because the dynamic multiplexer mounts children on demand.

### Explicit state machines (ARBORA-FLEET-R080 to R082)

Article XXXI requires each lifecycle to be a closed machine with one transition function. Three fleet lifecycles were implicit.

- Onboarding (`R080`) was a dict of strings. One failed pass after `max_attempts` ended in a terminal `failed`, and it depended on the process credential lease. `ARBORA-IDENTITY-R027.3` adds the recovery edge. Onboarding then retries once the lease is `Live`.
- Catalog serving (`R081`) was inferred from `None` checks and two booleans that were always equal. The state is now one field and the flags are derived.
- Connector control plane (`R082`) validates a record but has no transition function. `DesiredStatus` becomes a machine. `AuthorizationOutcome` becomes a projection of the medulla decision. Arbora keeps no second authorization machine.

The ontology children wait for the medulla core state-machine vocabulary row. The behaviour children do not.

Machine contracts (R080 to R082). Each row `.1` holds the closed state set, the terminals, the full transition table, the guards, the persisted field with file and line, and the typed refusal with its `machine`, `from_state` and `event` fields. Design paths:

- Onboarding: multiplexer handshake -> `HandshakeOnboardingScheduler` schedule (`arbora/fleet/onboarding.py:1107`) -> `FleetOnboardingService.run_pass` (`:914`) -> `onboard_fleet` (`:849`) -> `FleetOnboarding._record` (`:1223`) -> `transition` in `onboarding_machine.py`. The state sits in `FleetOnboarding.handshake` (`:327`). No terminal state exists. Wiring and hot-path proof: `ARBORA-FLEET-R080.4`.
- Catalog serving: `MCPMultiplexer` load and warm paths (`arbora/fleet/multiplexer.py:2508`) -> `transition` in `catalog_machine.py` -> `arbora/fleet/health.py:451` readiness flags. The state sits in `MCPMultiplexer._catalog_state`. `Closing` is terminal. Wiring and hot-path proof: `ARBORA-FLEET-R081.4`.
- Connector desired state: `ConnectorControlService.set_desired` (`arbora/control_plane/connectors/service.py:202`) -> `transition` in `machine.py` -> `desired_status` (`models.py:348`). No terminal state exists. Authorization is a projection of the medulla decision (the medulla elevation row and its `ElevationStatus`; pending: medulla branch only). Wiring and hot-path proof: `ARBORA-FLEET-R082.3`.

Ontology: the pack file `arbora/ontology/state_machines.ttl` declares the classes of rows `R080.3`, `R081.3` and `R082.3`. Each extends the core classes of the medulla core state-machine vocabulary row (pending: medulla branch only), with no `owl:imports`. Tests: one parameter id per legal edge, plus all illegal pairs, in each row's Verification cell.

### Two classes of MCP server
### City planet edits (ARBORA-FLEET-R160)
- **Owner.** Arbora owns the door, the rights and the grant. The engine owns the order and the bytes. The city owns the meaning of an entry and decides which entries are folded.
- **One pipeline.** The eleven operations are ordinary registry entries. The grant is no second plan mechanism: the plan flow confirms it once, and the handlers check it on every call.
- **One writer.** The grant names one principal. The engine compares the expected offset, so even two processes of that principal cannot fork the log.
- **Hide, then purge.** A reset or a restore adds a cut to the world record. That is one atomic step for any size of world, and it can be undone while the history lasts.
- **Special cases.** A small edit and a large brush use one append. The large one carries an approval.
- **Release order.** The rows need the engine release with the three stream rows. Until the pin has it, the operations refuse `UNAVAILABLE`.
- `ARBORA-FLEET-R160.1` to `ARBORA-FLEET-R160.7` provide the planet operations that `CITY-SOURCE-R014.2`, `CITY-SOURCE-R014.3`, `CITY-SOURCE-R014.7` and `UNDERSTORY-SURFACES-R030.4` consume. Contract: [contracts/city-planet-operations.md](contracts/city-planet-operations.md).
- `ARBORA-FLEET-R160.2` and `ARBORA-FLEET-R160.3` consume the ordered append, the paged read and the named trim of `MEDULLA-DURABLE-KERNEL-R899`, `MEDULLA-DURABLE-KERNEL-R900` and `MEDULLA-DURABLE-KERNEL-R898`, and the key-value records of `MEDULLA-DURABLE-KERNEL-R102.3`. Contract: [contracts/medulla-ordered-append-log.md](contracts/medulla-ordered-append-log.md).
- `ARBORA-FLEET-R161` provides the core projects that `CITY-WORLD-R139` draws as buildings. The answer is `{projects: [{project_id, title, role}], catalog_digest}`. Contract: [contracts/city-core-projects.md](contracts/city-core-projects.md).

The class of a server comes from the fleet file and the engine registry before any connection opens. A connector proves its release after it is served, and until then it carries a mark; a release that does not fit takes it out (`release_proof.py`). An external server is an operator-admitted registration with the credential it declared and no other.

- **Registry.** `ServerRegistry` (`arbora/fleet/server_registry.py`) holds one generic engine node per server and an event node per change. The fleet file is the authority for the servers it names: `ConfiguredView` (`arbora/fleet/configured_fleet.py`) holds them in memory, and a record of the engine can switch one off.
- **Class policy.** `policy_for` (`arbora/fleet/server_class.py`) is the one decision point. Transport, credential choice and gate choice all read it.
- **Admission.** `ServerAdmin` (`arbora/fleet/server_admin.py`) backs the six `fleet.server.*` operations. The handler reaches it through the `server_admin` service, so `api/ops` imports no fleet module.
- **Approval per call.** An external write tool not in the unattended list needs a plan approval for each call. `tool_needs_approval` decides. The gateway raises the confirm to a plan, and each direct path refuses without an approval reference.
- **Inert content.** `_external_item` is the one place external items are composed. It marks descriptions, keeps no prompt-composing field and sets `attended_only`.
- **Instructions.** The transport keeps the `initialize` instructions. The probe carries them into the digest, so a change holds the server.
- **Planned.** The stdio sandbox (R101.14), the typed engine record (R101.15) and `DeregisterServer` (R101.16) land later. Until the sandbox exists, an external stdio command runs with the rights of arbora's process. The admit preview and the documentation say so.

### Agent coverage of fleet tools (`ARBORA-FLEET-R137`)

The connector owns the answer and states it as facts in its pack. Importing the pack brings the facts into the graph, and one graph question answers which agents can use a tool and which one acts (`ARBORA-FLEET-R137.2`). `find`, the census and `ask` use that one question. Arbora writes no copy, and it adds no registry, table or ontology term. The fact property rolls up to the core properties for "uses a tool" and "acts with a tool". The facts grant nothing: policy and confirmation read the served hints, as `ARBORA-FLEET-R015.6` states.

## Cross-repo seams

- `ARBORA-FLEET-R085.2` consumes the fixture profiles of `SCION-CONNECTOR-CONTROL-R932`. Contract: [contracts/city-fixture-profiles.md](contracts/city-fixture-profiles.md).
- `ARBORA-FLEET-R103` provides the proof of an approval that `SCION-CONNECTOR-CONTROL-R986` redeems. Contract: [contracts/scion-approval-proof.md](contracts/scion-approval-proof.md).
- `ARBORA-FLEET-R094.4` provides the first-try report that `PIPE-GATES-R107` reads. Contract: [contracts/first-try-report.md](contracts/first-try-report.md).
- `ARBORA-FLEET-R089` provides the connection state that `OVERSTORY-APPS-R005.3` shows. Contract: [contracts/connection-state-read.md](contracts/connection-state-read.md).
- `ARBORA-FLEET-R137.1` and `R137.2` read the agent facts of `SCION-CONNECTOR-CONTROL-R961.9`. Contract: [contracts/agent-coverage.md](contracts/agent-coverage.md).
- `ARBORA-FLEET-R140.2`, `ARBORA-FLEET-R140.4`, `ARBORA-FLEET-R140.8`, `ARBORA-FLEET-R140.9` and `ARBORA-FLEET-R140.10` consume the screen provider, the shared session contract and the evidence store. Contract: [contracts/computer-use-door.md](contracts/computer-use-door.md).

The `Depends on` lines of requirements.md name each dependency by the row ID that owns it in the other repository.

### Amendments

2026-12-26: Withdrew `ARBORA-FLEET-R101.14`, `ARBORA-FLEET-R101.15` and `ARBORA-FLEET-R101.16` from the landed rows. Only planned behavior is described, and none of its tests exists.

2026-12-19: Added the rollup `ARBORA-FLEET-R140` (computer-use operations served through the one door) and its child rows `.1` to `.10`. This family owns the `fleet.call` classification (`ARBORA-FLEET-R015`, `ARBORA-FLEET-R015.6`) and the intent surface, so the serving slice of the owner-approved computer-use feature extends this family instead of creating a new family. The approval gate reuses the identity family rollup `ARBORA-IDENTITY-R660`; the measurement numbers derive from the baseline record stated in `research.md`.
