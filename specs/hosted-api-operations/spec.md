# ARBORA-OPS — Hosted API and intent operations

Part: arbora.ops — Served Operations API


## Purpose and user stories

As an authenticated operator, I can discover every Arbora capability through typed HTTP and six MCP intent verbs, invoke it under the same policy, and see a stable error or durable receipt. As an external contributor, I can add an operation in one registry and prove it is available on all allowed surfaces without hand-writing parallel authorization. As a fleet client, I can dynamically find and load native tools, prompts, resources, and skills without bypassing that authorization.

## Observable requirements

- **HO-01 Registry.** One immutable `OpSpec` registry defines stable dotted IDs, verb, typed parameters/results, binding, caller and executor scopes, principal rule, effect, confirmation, allowed surfaces, idempotency, stability, and audit class. A generated Medulla-bound op covers every wire-callable engine method except a reviewed exclusion naming its replacement or internal-only reason. Generated registry, descriptors, OpenAPI, clients, and digest are reproducible from pinned public package contracts.
- **HO-02 Invocation.** MCP, HTTP, A2A, and loaded fleet forwarders call one `invoke(op, params, verified_caller, surface, plan_ref?, idempotency_key?)` pipeline. It rejects unknown operations, forbidden surfaces, extra fields, caller-asserted identity/tenant, unverified identity, wrong principal kind, missing exact scopes, policy denial, or subject-read denial before effect. Caller-bound engine calls use verified caller claims. Service-executed operations require a caller domain scope, caller-side read check on the subject, allowlisted service scope, caller-owned durable records, and revocation rechecks for deferred effects.
- **HO-03 Effect and audit.** Exact read operations execute immediately. An exact write requires an idempotency key unless naturally idempotent. Natural-language selection never directly mutates. Destructive operations require a single-use ten-minute plan bound to operation, parameter digest, principal, tenant, policy revision, and registry digest. Human approval and identity administration initiated on MCP/A2A return a console step-up requiring the same human and fresh MFA. Governed write/admin effects reserve a durable tenant-scoped audit record *before* dispatch and link outcome/reconciliation after; an unavailable reservation refuses dispatch, and an uncertain post-effect write is marked indeterminate, never rolled back by claim. For Arbora-source `INDETERMINATE` only, the shared error envelope may expose `error.details.audit_ref` as the opaque string `arbora_audit:<request_digest>:<reservation_seq>`, at most 99 characters. The digest is exactly 64 lowercase hexadecimal characters; the sequence is canonical decimal in the unsigned 64-bit range (0 through 18446744073709551615). The error projection accepts only the audit adapter's JSON-encoded two-element list `[request_digest, reservation_seq]`: require a string of at most 89 characters before JSON parsing, the exact digest shape, and an integer sequence (never a boolean) within that range. Invalid references are omitted; already-public handles, legacy handle formats, arbitrary strings and raw audit JSON are not public alternatives. The existing fixed `audit outcome unavailable` reason may be preserved independently of whether the reference is valid; no backend messages, private identity values or arbitrary detail fields are reflected. Other error codes and sources do not expose this field, and unknown-code refusal is unchanged. The handle identifies a reservation and grants no access: reconciliation independently authenticates the caller and checks tenant and reservation access. Boundary tests cover zero and maximum sequence, input bounds before parsing, malformed/type/hex/PII rejection and source/code isolation; a cross-consumer check exercises actual audit-adapter preflight and receipt validation with a synthetic valid provider receipt, which is not durable-provider qualification.
- **HO-04 MCP.** The resident tools are `find`, `ask`, `why`, `write`, `act`, `manage`, `find_tools`, `load_tools`, `unload_tools`, and `multiplexer_status`. A loaded native tool is visible only to that session and invokes `fleet.call` through HO-02 on every call. Discovery includes fleet tools, prompts, resources/templates, skills, and connector pack items; `find_tools(browse=true)` replaces `list_catalog`. `find` merges registry and fleet matches. Discovery, load, and call re-evaluate exact scopes and Eunomia policy. The default load cap is 64, hard maximum 256, idle expiry one hour; explicit LRU eviction is opt-in. Each load response includes native name, schema, and a `fleet.call` fallback; list-change notification is sent and queued for clients that do not refresh immediately.
- **HO-05 HTTP.** Each op has `POST /api/v1/ops/{op_id}` and may expose a generated resource route. The API publishes authenticated registry/OpenAPI discovery, cursor pagination, idempotency header, CSRF for cookie sessions, and a common success/error envelope. Native login, OAuth, SCIM, A2A, MCP, webhook, health and metrics routes are inventoried protocol routes. Retired hand-written domain routes are removed only with their consumers migrated.
- **HO-06 Error/version contract.** Every response carries `api_version=v1` and a SHA-256 registry digest. Engine errors preserve engine code and retryability from its packaged public error contract. Fleet errors preserve child code and target. Arbora errors use a closed enum including `UNAUTHENTICATED`, `UNKNOWN_OP`, `SURFACE_NOT_ALLOWED`, `PRINCIPAL_NOT_ALLOWED`, `SCOPE_REQUIRED`, `SUBJECT_ACCESS_DENIED`, `INVALID_ARGUMENT`, `CONFIRMATION_REQUIRED`, `STEP_UP_REQUIRED`, `PLAN_EXPIRED`, `PLAN_MISMATCH`, `PLAN_STALE`, `POLICY_DENIED`, `POLICY_UNAVAILABLE`, `LOAD_CAP_EXCEEDED`, `UNKNOWN_TOOL`, `UNAVAILABLE`, `TIMEOUT`, `RATE_LIMITED`, and `INTERNAL`. Messages and logs omit tokens and private identity/tenant values. Stable ops only add optional fields or open enum members within v1. Breaking changes require a major version and migration note.
- **HO-07 Coverage.** Arbora publishes domain ops for identity/admin, access/approval, capacity, finance/markets, query/search/ontology/analytics, federation, ingestion, decision/retrieval/policy, work/evolution, agents/browser, telemetry/security/usage/memory/graph, fleet, and infrastructure. Public `eg.*` bindings cover remaining wire-callable engine methods. Uncomposed dependencies return typed `UNAVAILABLE`; discovery does not advertise them as ready.
- **HO-08 Policy.** Eunomia narrows scope/principal authority at discover, load, and call. When enabled and unreachable it fails closed. When off, exact scopes still filter. Policy revision invalidates cache and loaded visibility; destructive/admin decisions are never cached. `mcp:discover`, `mcp:delegate`, and `mcp:admin` are exact scopes with no implied admin shortcut. Human clients never receive service-only infrastructure grants.
- **HO-09 Fresh checkout.** A public clone can run registry/contract tests with pinned package artifacts and local fixture identities, without a sibling checkout, private network, live identity provider, scanner daemon, or deployed environment. Served tests may provision an ephemeral local stack and are identified separately.
- **HO-10 Parity inventory.** Every former hosted intent/granular tool has one documented destination operation or an intentional drop reason. Public generated clients and compatibility notes identify a migration path for browser, terminal and agent callers. A legacy endpoint is removed only when its public successor is exercised through real serving composition.
- **HO-11 Atomic cutover.** The serving process boots exactly one FastMCP loop, one multiplexer and the ten resident names, with native forwarders registered only by the audited factory. It mounts the generated `/api/v1` sub-application and an explicit protocol-route table. Stale instructions, dead routes and unmounted usage routes are repaired or retired in the same change. Failed attachment of a resident tool is a boot failure, not a degraded claim of availability.

## Capability coverage

The historical IDs below are stable trace IDs only. Every requirement needed to build them is stated here and in the local design, test, and task files. Rows with an external owner describe Arbora's required interface and acceptance boundary, not that owner's implementation.

| IDs | Arbora deliverable |
|---|---|
| ARBORA-OPS-R005, ARBORA-OPS-R006 | Consume packaged engine `methods`, `errors`, `scopes`, schemas, and wire-callable flags; reject absent/inconsistent contracts |
| ARBORA-OPS-R007, ARBORA-OPS-R008 | Operation registry, digest, engine binding and explicit exclusions |
| ARBORA-OPS-R009, ARBORA-OPS-R010, ARBORA-OPS-R036 | Single invocation/authority/effect/audit path and typed error envelope |
| ARBORA-OPS-R011, ARBORA-OPS-R012 | Six MCP intent verbs, typed discovery, bounded resolver, preview-only natural-language mutation |
| ARBORA-OPS-R013 | Generated `/api/v1` HTTP projection and protocol-route inventory |
| ARBORA-OPS-R014, ARBORA-OPS-R015, ARBORA-OPS-R016, ARBORA-OPS-R017 | Identity/admin, access, capacity, finance and markets operation families |
| ARBORA-OPS-R018, ARBORA-OPS-R019, ARBORA-OPS-R020, ARBORA-OPS-R021 | Query/ontology/analytics, federation, ingestion, decision/retrieval/policy operation families |
| ARBORA-OPS-R022, ARBORA-OPS-R023, ARBORA-OPS-R024 | Work/evolution, agents/browser, telemetry/security/usage/memory/graph operation families |
| ARBORA-OPS-R025, ARBORA-OPS-R026, ARBORA-OPS-R027, ARBORA-OPS-R028 | Generated clients and artifacts; drift, scope, authority and compatibility tests |
| ARBORA-OPS-R029, ARBORA-OPS-R030 | Atomic serving cutover, accurate public API documentation, old-route retirement |
| ARBORA-OPS-R032 | Identity dependency inversion through public ports and one serving composition root |
| ARBORA-OPS-R033, ARBORA-OPS-R034, ARBORA-OPS-R035 | Multi-kind dynamic fleet, Eunomia enforcement, resident multiplexer cutover |
| ARBORA-OPS-R001, ARBORA-OPS-R002, ARBORA-OPS-R003, ARBORA-OPS-R004 | Native MCP/REST host, A2A and agent assembly interface, removal of harvest duplication, FastMCP 4 bridge |
| ARBORA-OPS-R031 | Arbora publishes a complete legacy-verb/tool-to-op or intentional-drop inventory for the agent owner. Removal of its former tool code is accepted separately by that repository |
| ARBORA-OPS-R037 | Final Arbora facade over public engine/agent/connector contracts |

ARBORA-A2A-R006 and ARBORA-A2A-R005 are specified in [A2A task projection](../a2a/spec.md). Browser and terminal client migrations are downstream consumer contracts. The server must publish a generated client and keep both surfaces equivalent.

## Required operation families

Each family below uses the same typed registry, invocation steps and error envelope. A listed operation denotes a required public contract. Implementation must bind to a released engine method or an existing Arbora service before it is advertised as available. List/get paths are scoped to the caller's readable objects and cursor-paged. Every mutation declares exact idempotency and audit class.

| Family and stable IDs | Inputs, output and authority rule | Acceptance observation |
|---|---|---|
| `identity.self.*`, `identity.users.{list,get,search,create,disable,enable,deprovision,unlock,force_logout,admin_reset}`, `identity.sessions.{list,revoke}`, `identity.api_keys.*`, `identity.service_accounts.*`, `identity.roles.*`, `identity.groups.*`, `identity.idps.{list,get,set,dry_run}`, `identity.policy.{get,set}`, `identity.mode.{status,transition}`, `identity.issuer.rotate`, `identity.audit.{list,export,verify}`, `identity.scim_clients.*` | Typed principal IDs, cursor/limit, policy or IdP models; self-service under own identity, admin reads require `identity:read`, mutations require `identity:admin`, `HUMAN_UNDELEGATED`, fresh MFA console confirmation; no arbitrary target impersonation | Admin can enumerate and safely mutate only authorized tenant objects; MCP/A2A starts step-up but cannot finish console actions |
| `access.elevation.{request,list,revoke,approve,deny}`, `approvals.{list,grant,deny}`, `access.leases.{list,get}`, `access.check`, `access.explain_policy` | Request binds subject, requested scope, reason, expiry and evidence. Approval binds exact request and distinct qualified human where required. Check/explain returns decision and reason without expanding authority | Same deny/approve outcome across surfaces, no self-approval or scope inference. Revocation takes effect before next call |
| `capacity.{status,cells.update,throttle.status,throttle.mode}` | Read capacity/throttle cells by tenant/child. Updates require exact admin scope and bounded mode enum (`observe`, `enforce`) with idempotency | Status is consistent with engine capacity cell. A denied update does not alter throttle |
| `finance.{alerts.inbox,subscriptions.*,tracked.*,backfill,scan,explain_flip,orders.{propose,status,approve,deny},positions.*,paper.*}`, `markets.{list,get,chart,scanner,macro,shares,analysis_snapshot}` | Finance reads require `finance:read`; governed order action requires proposal, owner/subject check, two-person or console approval as classified; markets reads use service executor only after caller domain/read check | A market read cannot use Arbora service scopes to see another user's data; order intent cannot place an unapproved live order |
| `query.{uql,sparql,sql,sql_schema}`, `search.*`, `indexes.*`, `ontology.*`, `analytics.series.*` | Typed query text/AST, parameters, budget, pagination and explain/profile result. Caller-bound engine execution. No local second ontology store or SQL interpolation | UQL/SPARQL/SQL honor tenant and budget. Ontology routes reach registered ops rather than missing legacy tools |
| `federation.sources.{register,list,get,share,unshare,probe}` | Source descriptor/owner/grant and read-only probe; registration and sharing are governed writes, probe result redacts credentials | Foreign source is visible only to owner/grantee, and revocation blocks subsequent scan |
| `ingest.repositories.index`, `ingest.sources.{list,status,sync}`, `ingest.packs.*`, `ingest.jobs.*`, `ingest.drift.{list,get,repair_propose,repair_approve}`, `ingest.embedding.{admit,reembed}` | Source/pack IDs, sync mode, job cursor, drift evidence and approval. SDK runner via typed public port, never direct private ingest implementation | Sync returns durable job/receipt. Drift repair previews and audits effect. Absent runner returns `UNAVAILABLE` |
| `decide.*`, `retrieval.*`, `context.*`, `freshness.*`, `policy.*`, `swarm.*` | Typed evidence, candidate, policy and provenance IDs. Decision commit is service-only and caller read access is checked before materialization | Provenance is visible on result. Caller cannot commit an agent decision using a human token |
| `work.{offers.*,items.*,status}`, `evolution.{loops.*,schedules.*,proposals.*}` | WorkItem/offer IDs, loop state, schedule, cursor and proposal. Arbora daemon hosts status/run/pause facade, while durable state remains with owner service | Run/pause requires `loops:control`, reads `loops:read`. Replay/idempotency yields one durable run |
| `agents.*`, `browser.*`, `rlm.*`, `fleet.{catalog.search,tools.load,tools.unload,status,call}` | Agent/task, browser lease/call, RLM and fleet item IDs. Loaded child calls use caller credential or explicit service deputy path | Every loaded native tool reaches `invoke`. Browser effect has lease and confirmation. No direct child bypass |
| `telemetry.*`, `security.*`, `ops.{doctor,config,backup,restore,tenants}`, `usage.*`, `memory.*`, `graph.*` | Cursor-paged reads from engine/service; backup/restore/tenant changes are destructive admin operations with console step-up and durable audit | Usage reads use engine authority; backup/restore cannot be launched from a plain MCP/A2A confirmation |
| `harness.components.{list,get}`, `harness.lessons.retrieve`, `harness.evolution.{report,adopt}` | Component and lesson IDs, task class, deficiency, trajectory features, and the decision record id. Reads are caller-bound under `kg:read`. The adoption is service-only and requires the MEDULLA-DECISION-ENGINE-R803 decision record | A denied caller sees neither the contrast nor the record. A human token cannot adopt |
| `source.{tree,blob,diff,history,blame,commit,land,revert}`, virtual checkout stream, git smart-HTTP read | Tree/blob/changeset references at revision. Reads are caller-bound under the path ACL. `source.commit` submits a changeset; `source.land` applies the server-side landing policy; `source.revert` is destructive | A denied path refuses with zero effects. A failed fast gate refuses landing. Mirror sync stays with the repository-manager connector |

The Arbora contribution includes a machine-readable former-tool inventory: each old intent/granular name maps to one stable op ID or a documented drop with a reason. The agent owner can delete its old resolver and tool definitions only when this inventory, parity tests, and generated client are published. The server never imports that old implementation at runtime.

### Owner-bound projections (ARBORA-OPS-R054–R058, R061, R063)
- **R054 Technique-bound benchmark.** AU must bind all five serving techniques to the model/configuration and measured evidence before activation.
- **R055 Process remediation.** Keep proposals separate from termination; require run/process-bound approval and the AU liveness contract.
- **R056 Changeset review.** Require source-bound evidence for five flaw classes and the owner review contract.
- **R057 Prompt serialization.** Require deterministic JSON and a semantic difference oracle after EG and SDK contracts publish.
- **R058 Table browser.** Keep the read-only projection unavailable until WebUI and EG bindings are assigned.
- **R061 Indexed usage.** Define a separate authenticated projection for EG's indexed model/project/agent token and cost aggregates. Preserve owner accounting, currency uncertainty, and the producer latency profile; keep run metrics and context-budget semantics separate.
- **R063 Retrieval evaluation and context.** Define typed Medulla-backed comparison and context reads over identical evaluation inputs. Preserve original-text UTF-8 byte offsets and bounded authorized spans; Arbora does not score retrieval locally.

## Acceptance

1. Every public method and route is either an operation or an explicitly inventoried protocol route, and every supported operation has identical allow/deny semantics across allowed surfaces.
2. A denied, revoked, stale, or ambiguous mutation creates no effect; a successful governed effect has reservation and outcome evidence.
3. The generated contract, package, and fresh-checkout gates pass at the exact default-branch commit. An ephemeral served call proves MCP and HTTP reach the same handler and durable owner.
4. The scoped quality gates in [test-spec.md](test-spec.md) pass without suppressions, copied authority logic, or undisclosed private environment dependencies.

Requirement IDs are defined in [requirements.md](requirements.md). The generator computes the state of each ID.

## Additional owner requirements

- `ARBORA-OPS-R024.1.1`: Owner scope and complete acceptance are defined in requirements.md.
- `ARBORA-OPS-R014.1`: Owner scope and complete acceptance are defined in requirements.md.
- `ARBORA-OPS-R022.3`: Owner scope and complete acceptance are defined in requirements.md.
- `ARBORA-OPS-R022.4`: Owner scope and complete acceptance are defined in requirements.md.
- `ARBORA-OPS-R053.7`: Owner scope and complete acceptance are defined in requirements.md.
- `ARBORA-OPS-R021.2.1.1`: Owner scope and complete acceptance are defined in requirements.md.
- `ARBORA-OPS-R050.2.1`: Owner scope and complete acceptance are defined in requirements.md.
- `ARBORA-OPS-R009.1`: Owner scope and complete acceptance are defined in requirements.md.
- `ARBORA-OPS-R053.8`: Owner scope and complete acceptance are defined in requirements.md.
- `ARBORA-OPS-R059`: Owner scope and complete acceptance are defined in requirements.md.
- `ARBORA-OPS-R060`: Owner scope and complete acceptance are defined in requirements.md.
- `ARBORA-OPS-R062`: Owner scope and complete acceptance are defined in requirements.md.
- `ARBORA-OPS-R064`: Owner scope and complete acceptance are defined in requirements.md.
- `ARBORA-OPS-R065`: Owner scope and complete acceptance are defined in requirements.md.
- `ARBORA-OPS-R066`: Owner scope and complete acceptance are defined in requirements.md.
- `ARBORA-OPS-R861`: Owner scope and complete acceptance are defined in requirements.md.

## Shared execution explorer

The bounded read-only graph and public node-record contracts are specified in
`ARBORA-OPS-R021.4.8` and `ARBORA-OPS-R021.4.9`. They extend run replay without
changing the accepted scope of `ARBORA-OPS-R021.4.7`. Nested lineage, transcript
availability and child interaction are not implied by existing flat events.

## User Scenarios & Testing

### User Story 1 - Operate through one typed registry (Priority: P1)

An authenticated operator discovers every Arbora capability through typed HTTP and the six MCP intent verbs. The operator invokes each capability under one policy and sees a stable error or a durable receipt.

**Acceptance Scenarios**:

1. **Given** an authenticated caller with the exact scope, **When** the caller invokes an operation on MCP or HTTP, **Then** both surfaces reach one handler and return the same allow or deny code.
2. **Given** a denied, revoked or stale mutation, **When** the caller invokes it, **Then** the operation creates no effect.

### User Story 2 - Add an operation in one place (Priority: P2)

An external contributor adds an operation to the registry. The contributor proves it on every allowed surface without writing parallel authorization.

**Acceptance Scenarios**:

1. **Given** a new registry entry, **When** the generators run twice, **Then** the contract artifacts are identical and the drift gates pass.

### User Story 3 - Drive graph-native development over MCP (Priority: P2)

A coding harness asks the artifact graph for the next unblocked task, starts an orchestrated run and observes it. A reviewer lists and accepts proposals. Every change lands as a pull request.

**Acceptance Scenarios**:

1. **Given** a repository in mode `development`, **When** the harness starts a run, **Then** the engine picks the tasks and arbora returns the run ID.
2. **Given** a repository in mode `reference`, **When** the harness starts a run, **Then** arbora refuses the run.
3. **Given** a proposal, **When** the reviewer accepts it, **Then** the engine opens a pull request and arbora writes no file under `specs/`.

### User Story 4 - Steer autonomous deliveries over MCP (Priority: P2)

An owner lets the platform deliver open rows as pull requests. Arbora carries code-host events to the engine and serves the delivery operations. The owner approves the head commit before any merge arming.

**Acceptance Scenarios**:

1. **Given** a signed check event on a followed proposal, **When** arbora receives it, **Then** the engine receives one `DeliveryFeedback` call.
2. **Given** an event with a bad signature, **When** arbora receives it, **Then** arbora refuses it and forwards nothing.
3. **Given** an `arm` verdict without an owner receipt on the head, **When** the platform asks to arm, **Then** arbora refuses with `MERGE_APPROVAL_REQUIRED`.
4. **Given** a full set of slots, **When** a person answers a delivery question, **Then** the answer still reaches the run.

### User Story 5 - Run a process model as a governed agent DAG (Priority: P2)

As an operator, I run a stored process workflow through one served operation. A human task waits for my approval, and a gateway follows the engine's branch verdict.

**Acceptance Scenarios**:

1. **Given** a workflow with a tool task, an approval task and an exclusive gateway, **When** I call `process.run` and approve, **Then** the run resumes and takes one arm.
2. **Given** the same run, **When** I reject the approval, **Then** the run ends as rejected and skips the dependents.

### User Story 6 - Remember, correct and review facts through the door (Priority: P1)

A caller recalls memory, asks what the graph believed at an earlier time, supersedes or invalidates a fact after a preview, and resolves a contradiction. A new tenant reaches a first answered question with one operation.

**Acceptance scenarios**:

1. Given a tenant graph with intervals across a year, When a caller finds `what did we believe about X last March`, Then `query.as_of` is listed and an as-of read returns the facts valid then.
2. Given a fact that changed, When the caller previews `fact.supersede`, Then the preview lists the interval it will close and the live facts it will not touch, and nothing changes until the execute.
3. Given an open contradiction, When a reviewer resolves it with a winner, Then the loser's interval closes in one batch, the closed intervals are returned and the audit record names the reviewer.
4. Given a fresh deployment, When an admin calls `onboard.first_agent`, Then the receipt shows at most 15 steps, 0 errors and at most 10 minutes wall clock.

### Edge Cases

- A fleet child is unreachable. The operation returns the typed error `UNAVAILABLE` and is absent from usable discovery.
- The audit outcome link fails after an effect. The caller receives `INDETERMINATE` and the reservation remains for one reconciliation.
- A run ID or proposal ID of another tenant returns a non-disclosing refusal.
- Promotion of a repository to mode `evolving` without operator approval leaves the mode unchanged.
- The platform principal asks a connector to merge. The registry refuses with `MERGE_BY_PLATFORM_REFUSED`.
- A restart leaves a pull-request comment without a receipt. Arbora reconciles it before any retry.

## Requirements

- **FR-001**: The registry must hold one immutable operation set with a digest and exact bindings to engine methods. Rows: `ARBORA-OPS-R007`, `ARBORA-OPS-R006`.
- **FR-002**: Every surface must reach one invocation path with one authority, effect, audit and error envelope. Rows: `ARBORA-OPS-R009`, `ARBORA-OPS-R010`.
- **FR-003**: The six MCP intent verbs must discover and invoke operations without direct mutation from natural language. Rows: `ARBORA-OPS-R011`, `ARBORA-OPS-R012`.
- **FR-004**: The artifact graph must be read through registered engine competency queries, with no per-question operation. Rows: `ARBORA-OPS-R896.1`.
- **FR-005**: Project mode must change only through a served operation, and promotion to `evolving` must need operator approval. Rows: `ARBORA-OPS-R896.2`.
- **FR-006**: An implementation run must start and be observed through served operations. Rows: `ARBORA-OPS-R896.3`, `ARBORA-OPS-R896.4`.
- **FR-007**: Proposals must be listed and reviewed through served operations and must land only as pull requests. Rows: `ARBORA-OPS-R896.5`.
- **FR-008**: Autonomous deliveries must be read and steered through served operations, and code-host events must reach the engine. Rows: `ARBORA-OPS-R896.7`, `ARBORA-OPS-R896.8`, `ARBORA-OPS-R896.9`, `ARBORA-OPS-R896.12`.
- **FR-009**: Merge arming must need an owner receipt on the head commit, and every delivery write must be a governed effect. Rows: `ARBORA-OPS-R896.10`, `ARBORA-OPS-R896.11`.
- **FR-010**: A stored process workflow must run as one admitted agent DAG with served approvals and engine-decided branches. Rows: `ARBORA-OPS-R898`.
- **FR-011**: Every prompt entry point must accept audio and other media parts, turn them into text through one modality seam (audio through the fleet's speech-to-text capability), keep the original as an attachment linked to its derived text, and refuse with a typed code when no capability is reachable or a limit is exceeded. Rows: `ARBORA-OPS-R899`.
- **FR-012**: Agent presence is served on one channel with an explicit snapshot interval and a bounded update rate; durable revisioned snapshots make the same virtual world visible after refresh and to every authorized viewer. Rows: `ARBORA-OPS-R915`, `ARBORA-OPS-R915.1`.
- **FR-013**: The activity stream is served from run-trace provenance; arbora invents no activity. Rows: `ARBORA-OPS-R916`.
- **FR-014**: The task operations a client calls answer closed, published types, so client types are generated and never hand-written. Rows: `ARBORA-OPS-R989`, `ARBORA-OPS-R989.1`, `ARBORA-OPS-R989.2`, `ARBORA-OPS-R989.3`.
- **FR-015**: A person reads one activity feed of their own tasks and elevations and may register devices that a task state change wakes. Rows: `ARBORA-OPS-R990`, `ARBORA-OPS-R990.1`, `ARBORA-OPS-R990.2`, `ARBORA-OPS-R990.3`.
- **FR-016**: Memory recall, remember, fact supersession and invalidation, and as-of reads must be served as intent operations over existing engine methods, with a preview before any interval closes and with the caller's tenant on every call. Rows: `ARBORA-OPS-R897.9`.
- **FR-017**: Contradictions must be listed and resolved through served operations that close the losing interval in one batch and name the principal in the audit record. Rows: `ARBORA-OPS-R897.10`.
- **FR-018**: One served operation must take a fresh tenant to a first answered, grounded question and return a receipt of wall clock, steps and errors. Rows: `ARBORA-OPS-R898.9`.
- **FR-019**: Comparisons run again on a new release, each week gets one evolution report, and a person signs off a release once. Rows: `ARBORA-OPS-R022.2.14`, `ARBORA-OPS-R022.2.15`, `ARBORA-OPS-R853.8`.
- **FR-020**: Outreach leaves only through one gate that needs eligibility and the approval of a person. Rows: `ARBORA-OPS-R200`.
- **FR-021**: A person must stop all background acts at any time, and only a person must lift the stop. Rows: `ARBORA-OPS-R022.2.24` to `ARBORA-OPS-R022.2.33`.
- **FR-022**: Each person must read what waits for their review and must decide it once, side by side with others. Rows: `ARBORA-OPS-R918.61` to `ARBORA-OPS-R918.67`.
- **FR-024**: An act that needs two approvers must run after two different people have approved it. Rows: `ARBORA-OPS-R918.3.1`, `ARBORA-OPS-R918.3.2`, `ARBORA-OPS-R918.3.3`.
- **FR-023**: Each mode that lets arbora approve must state what it does, on every surface, as long as it is on. Rows: `ARBORA-OPS-R918.68` to `ARBORA-OPS-R918.71`.
- **FR-025**: Use of the apps is recorded and can be asked about. Rows: `ARBORA-OPS-R501`.
- **FR-026**: Storage quotas are set and read, and a person sees used and free room. Rows: `ARBORA-OPS-R502`.
- **FR-027**: A person sees at a run which state, translator or edit took part, and can switch it off. Rows: `ARBORA-OPS-R929.4`.

## Success Criteria

- **SC-001**: One operation returns identical allow and deny codes on MCP and HTTP. Rows: `ARBORA-OPS-R009`.
- **SC-002**: A run driven by the artifact graph over MCP ends with one pull-request request and no write under `specs/`. Rows: `ARBORA-OPS-R896.6`.
- **SC-003**: A delivery journey over MCP ends merged with zero merge calls by the platform principal. Rows: `ARBORA-OPS-R896.13`.
- **SC-004**: An as-of read of a 10^5-edge neighbourhood costs p95 <= 60 ms engine time plus p95 <= 15 ms door overhead. Rows: `ARBORA-OPS-R897.9`.
- **SC-005**: Resolving 100 contradictions through the door costs p95 <= 120 ms each. Rows: `ARBORA-OPS-R897.10`.
- **SC-006**: A first answered question on a fresh deployment takes <= 10 minutes, <= 15 steps and 0 errors. Rows: `ARBORA-OPS-R898.9`.
- **SC-007**: No served path delivers a message to a suppressed or unapproved prospect. Rows: `ARBORA-OPS-R200.3`, `ARBORA-OPS-R200.4`.

## Assumptions

- The engine owns every artifact-graph fact, dispatch decision and proposal. Arbora serves, admits and audits them.
- Cross-repository seams are named by row ID on both sides, in the medulla contracts `spec-artifact-graph.md` and `proposal-review.md`.
