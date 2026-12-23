# ARBORA-OPS — Implementation plan

## Summary

Delivery phase: P1

Its rows serve P1: the scenario `ARBORA-ACCEPTANCE-R006.1` calls the served operations that this spec registers.

This plan serves the rows of `ARBORA-OPS` in requirements.md. Arbora serves one typed operation registry over MCP and HTTP. The graph-native development rows `ARBORA-OPS-R896.1` to `.6` add artifact-graph reads, project mode, run start and observation, and proposal review. The engine owns every fact and decision. The earlier design record stays under Phase 1.

## Technical Context

- **Language/Version**: Python 3.14 (floor 3.12)
- **Primary Dependencies**: The packaged engine contract, the connector SDK and the MCP library. Each row names more.
- **Storage**: The medulla engine. Arbora holds no durable store of its own.
- **Testing**: pytest. Each row names the test and the proof level that it needs.
- **Target Platform**: Linux hosts and CI runners
- **Project Type**: Service with MCP and HTTP surfaces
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
specs/hosted-api-operations/          existing: spec.md, plan.md, requirements.md, tasks.md, test-spec.md
arbora/api/ops/development.py         new: artifact reads, project mode, run start and status, proposal review (R896.1 to R896.5)
tests/api/test_development_surface_served.py   new: served proofs of R896.1 to R896.6
```

## Phase 0: Research

The rows before R857.3 hold no unknowns. Rows R857.3 to R857.5, R923 and R924 compare the served surface with two public projects, and [research.md](research.md) records each decision and each rejected option.

## Phase 1: Design

- **Owner.** arbora: `arbora/api/invoke` owns the admission path, `arbora/api/ops` owns the operation definitions and their composite handlers, and `arbora/api/registry` owns the typed `OpSpec` and `Registry` surface; the engine (`medulla`) owns every durable fact and its revision, and the viewer renders the served projection.
- **Cohesion.** one operation family per module: the handler, its param and result types, and the `operations()` tuple live in one file (`arbora/api/ops/presence.py`, `arbora/api/ops/activity.py`, `arbora/api/ops/fleet_city.py`), and `arbora/api/ops/registry_factory.py` is the only place that curates which modules are registered.
- **Dependency direction.** op modules import the typed port protocols, the admission types and the shared `build_read_op` helper; the served process composes the engine ports as bindings into the runtime; op modules never import the engine wire surface, and no module reaches into the curation list to register itself.
- **Interface depth.** the caller sees only the operation id and its JSON schema; admission, policy, subject, effect, idempotency and audit are hidden behind `invoke`, and each operation exposes one handler and one result model (`arbora/api/ops/presence.py` reached from `arbora/api/invoke/executor.py` and `arbora/api/mcp/verbs.py`).
- **Special cases.** the governed heartbeat is the only write among these rows: subject-bound to the verified caller principal, fenced by `expected_revision` and rate-limited; the other city operations are reads; and operations awaiting the engine wire surface stay unregistered (fail-closed) rather than served as stubs that can only answer `UNAVAILABLE`.
- **State.** arbora holds no durable state of its own: the heartbeat's in-process fence is a presentation guard only, and the engine city-state store is the source of truth for revisions and accepted updates; snapshots are served from the engine `simulated_at`.
- **Environment.** the snapshot cadence is configuration (`presence.snapshot_interval_s`, default 5 seconds) read through `ArboraConfig`; nothing else varies by deployment.

### Existing wiring to reuse

`arbora.mcp_server.runtime` owns the served FastMCP loop, verified session scope, 320-second bounded dispatch, and `runtime.graph_client(tenant)`. `arbora.gateway.graph_api.register_graph_routes` composes the REST host. `arbora.fleet.multiplexer` owns per-session loading, forwarding, notifications, and child lifecycle. `arbora.a2a` already has authenticated unary task methods. `arbora.webui_host.mcp_delegation` must use the same public invocation boundary. These are migration seams, not new parallel servers. Engine state belongs to `medulla`. Decisions, context, traces and durable WorkItems belong to `medulla`. `meristem` is the agent harness that applies engine decisions. Connector ingestion belongs to `agent-connector-sdk` (SCION-CONNECTOR-CONTROL-R005). Connector effects belong to the SDK and fleet. Arbora authenticates, composes, supervises, routes and projects.

### Component and data flow

```mermaid
flowchart LR
  C[MCP / HTTP / A2A / fleet forwarder] --> S[verified surface adapter]
  S --> I["invoke: validate, scopes, policy, subject, effect, audit"]
  I --> R[one typed operation registry]
  I --> E[engine client under caller claims]
  I --> A[agent service via public port]
  I --> F[fleet gateway under caller credential]
  I --> D[durable audit and plan lease]
  R --> G["generated OpenAPI, schemas and clients"]
```

Use immutable `OpSpec` data grouped by domain. An engine binding is generated from the versioned packaged method schema; a composite binding names a typed Arbora service function. A curated alias suppresses the corresponding generated `eg.*` op so each wire method has exactly one owner. `Registry.digest` hashes canonical sorted schema and policy metadata. Route/verb factories create a single HTTP and MCP wrapper per operation family, never duplicated per-domain authorization.

The invocation order is: resolve and allowed surface. Strict params including authority-field rejection. Authenticate. Principal kind. Exact caller scopes. Eunomia decision. Caller-side subject access for service execution. Effect preview/confirmation. Durable audit reservation for governed effect. Execute under caller claims or allowlisted service identity. Record outcome. Map to one envelope. The service executor stamps the verified caller as record owner, refuses caller-supplied owner, and rechecks authorization before deferred work. A post-effect audit failure returns an indeterminate receipt and reconciliation handle.

### Wire contracts

`POST /api/v1/ops/{op_id}` accepts the operation's JSON schema; `Idempotency-Key` is required for non-natural write ops. `GET /api/v1/registry` is caller-filtered and returns a digest ETag. `GET /api/v1/ops` and OpenAPI expose only public schema metadata; sensitive discovery is filtered per caller. Resource routes, including identity and fleet catalog paths, are generated from `HttpShape` and use the same handler. `Arbora-Plan-Ref` resumes a plan. HTTP preview returns 428 with `CONFIRMATION_REQUIRED` or `STEP_UP_REQUIRED`. MCP returns the same envelope in tool result. `meta.registry_digest` and `meta.api_version` are mandatory.

The current MCP surface is ARBORA-FLEET-R029: six intent tools plus two Apps launchers. `find` accepts `op` or natural-language `intent`; exact operation IDs and typed params are required before effect. Verb ceilings are enforced (`ask/find/why` read, `write` write, `act` operational effects, `manage` admin). Discovery returns authorized schema descriptors. A bounded cache and tenant/policy-partitioned outcome ranking may improve suggestions. They must never turn fuzzy text into an unconfirmed mutation. Fleet discovery and status use `find`, invocation uses `act`, and mounts/releases use `manage` (ARBORA-FLEET-R029). Reuse ARBORA-FLEET-R011/R013 registry/discovery machinery and ARBORA-OPS-R007/R011/R012; add only missing operation wiring and no duplicate registry or disclosure rollup. Native child forwarding calls `invoke("fleet.call", ...)`; no transport calls bypass it. The child call uses the caller's delegated credential or a declared service-execution rule with the same deputy checks. `ToolAnnotations` classify read/destructive effects; unannotated means write; a reviewed manifest can tighten to admin.

Scopes are exact. `mcp:discover` and `mcp:delegate` do not imply each other; `mcp:admin` is not a super-scope. `finance:read`, `fleet:read/control`, `loops:read/control`, `ops:read/admin` and every operation scope must exist in the public engine registry. `EUNOMIA_TYPE=off` still enforces scopes; enabled PDP failure returns `POLICY_UNAVAILABLE`. Decisions cache at most 30 seconds by principal, revision, item, action; admin/destructive are uncached. A revision invalidates loaded visibility and sends list-change notifications. The enabled/disabled mode behavior is testable with an in-process fixture PDP.

Error source is `engine`, `fleet`, or `arbora`. Engine error codes pass through unchanged from the packaged error contract; Arbora owns one mapping table for its closed enum. Details may include missing public scope names or a public target name, never secrets or private actor/tenant values. Timeouts and unknown outcomes remain typed errors. Stable API compatibility is checked against the merge base of public generated registry artifacts.

### Migration and implementation order

1. Pin a public engine wheel that ships method/error/scope schemas. Add registry data and direct bindings. Check exact coverage and exclusions.
2. Add invocation, policy, error, audit-reservation, and plan-lease services with fixture-backed tests. Reuse verified-session middleware and current server/client composition.
3. Add MCP verbs, multi-kind fleet adapters, HTTP factory and generated clients. Build one end-to-end vertical slice before expanding domain op tables.
4. Add each domain family by moving handlers out of existing registrars. For missing upstream methods, make a typed unavailable op and defer advertisement until a released contract exists.
5. In one integration change, mount the ten resident tools and `/api/v1`. Route loaded forwarders through `invoke` and migrate consumers. Delete duplicate registrars/routes and stale instructions in that same change. Keep one owner loop and one multiplexer instance.
6. Run [test-spec.md](test-spec.md), publish exact revision evidence, then mark individual capabilities `ACCEPTED`.

The retirement inventory is a checked artifact produced from the existing host registration table and the new registry. Each prior tool/route is labeled `mapped` with its new op ID or `dropped` with a reason and consumer search result. The cutover check enumerates FastMCP tools, Starlette routes and A2A methods at runtime and rejects undeclared extras. It also scans source for ad hoc `mcp.tool`, route registration, and child transport dispatch outside the approved factories. A transition is atomic for supported callers: generated client release, server mount, caller migration and old endpoint removal are reviewed together; no permanent fallback dispatcher remains. External clients receive v1 contract and migration note before stable path removal.

### Fresh-checkout and quality design

- Run `uv sync --extra test` and `uv run pytest tests/api tests/fleet`.
- Run `uv run ruff check .` and `uv run ruff format --check .`.
- Run `uv run mypy arbora` with public pinned wheels and fixture identities.
- CI may provision an ephemeral local engine/agent stack for served tests. No check requires a private host or credential.
- Repository hooks run CCCC, KISS, jscpd, and Dupehound scans. Meet configured thresholds, including zero new clone pairs. Do not lower or suppress them.
- Keep registry domain tables small. Prefer step tables over nested branching. Use one endpoint factory per surface and generated declarative types. Avoid repeated function bodies.
- Eliminate the old implementation during cutover. Scanners and reviewers must see one authority.

### Gateway carry-over: dashboard, Live Artifacts, widget

Cross-repo ID: ARBORA-HOST-R005. The meristem deletions are recorded by the commits below. Provenance: meristem commits 0eb67c99c (dashboard router), 902f906ca (Live Artifacts router), 7717d2e62 (genius_agent widget).

Deleted dashboard router: prefix `/api/dashboard`. Every route except `/health` requires read capability; mutations require write capability. Capabilities: gateway:read, gateway:write, gateway:admin, admin. API-key callers are unrestricted:
- GET `/layout` and PUT `/layout`: read and persist the dashboard layout (shared YAML, reads always go back to disk).
- GET `/data`, GET `/data/{service_id}`: widget data for all or one service; the id must match a safe pattern, unknown service returns 404.
- GET `/full`: layout and data in one call. GET `/data-subset?widget_id=...`: only the named widgets, loaded concurrently, never computing unsubscribed ones.
- GET `/widgets`: widget types available. GET `/discover`: layout auto-discovered from the MCP config.
- GET `/health`: always 200 with the shared truthful health report, `Cache-Control: no-store`.
- GET `/daemon/status`, GET `/daemon/shards`, POST `/daemon/start`: consolidated background daemon state, engine shard topology and reachability, ensure daemon running.
- POST `/hydrate/{source}`, POST `/hydrate`, GET `/hydration-status`: trigger hydration for one or all sources, and read source status. 422 on a malformed source, 500 when no active engine, sanitized error payloads.

Deleted Live Artifacts router (no router-level auth in the old module):
- POST `/api/artifacts`: create from name, template, data, source query, source node ids and model. Provenance records model, query and evidence ids. Bounded-JSON violation returns 400. Response is artifact id and rendered output.
- GET `/api/artifacts/{artifact_id}`: full artifact, 404 when absent.
- POST `/api/artifacts/{artifact_id}/refresh`: with inline `data` the body becomes the new derivation. Otherwise a registered source resolver re-derives from the graph (the default resolver preserved prior data). Returns ok, reason and rendered output. 404 when absent. A failed refresh preserves the prior render.
- Stores: the shared Live Artifact store and refresh service, a module singleton. Caller: `server/app.py` mount only; the KG source installer was deleted with the router.

Deleted Agent summary widget: dashboard tile with type genius_agent, env prefix GENIUS_AGENT and observability category. Its fields were agents, skills, mcp_tools and status. Its data call returned hardcoded numbers and never contacted anything.

#### Design in this repository

- Dashboard: owned by the existing dashboard router module and its aggregator, config manager and registry under the gateway package. No new module; add census and capability tests only.
- Live Artifacts: new router module `arbora/gateway/artifacts_api.py` (to be created) with typed request model, a store port and a refresh port declared in the gateway ports module, and a register function that mounts the three routes. The store and refresh service come from a public `agent_utilities.api` export (prerequisite row); arbora never imports the meristem knowledge-graph package directly.
- Pass the source resolver as a port argument, never a module global. The host supplies a graph-backed resolver. The default preserves prior data.
- Agent summary widget: nothing to build.

#### Wiring

- Dashboard: the register function in the dashboard router module mounts routes and the websocket; already called by the host.
- Artifacts: the host composition point already mounts graph and usage routes. It calls a new register function for artifacts. Authentication: reuse the dashboard capability dependencies unchanged, as decision D3 states below. Use gateway:read for GET and gateway:write for POST, plus the gateway:admin and admin supersets. These are identity capabilities, not engine registry scopes. The old router had no router-level check, so this is an intentional tightening, called out in the parity table.
- Config: the artifact store location follows the meristem store default; no new env key.

Out of scope:

Out of scope: moving the Live Artifact store or refresh service from agent-utilities. Also out of scope: new dashboard widgets, layout-format changes, and an MCP artifact tool. The research-artifact tool is unrelated.

#### Caveat resolutions (design, 2026-10-10)

##### D2 Dashboard route parity (CONFIRMED by reading both files)

Compared `git show 0eb67c99c^:agent_utilities/gateway/api.py` (328 lines) with `arbora/gateway/dashboard_api.py` (389 lines). Both define the same 15 REST routes. The only addition is the websocket `/ws/dashboard` (moved from agent-webui; not part of the old router). Shared helpers are line-for-line equal. These include `_SERVICE_ID_RE` and the read and write capability sets (`gateway:read`, `gateway:write`, `gateway:admin`, `admin`; write excludes `gateway:read`). Both leave API-key callers unrestricted and exempt `/health` in the read dependency. Both fail closed with 403 when capability resolution raises and set `Cache-Control: no-store` on health. Supporting modules differ only in import paths, a naive-UTC `_naive_utcnow` replacing deprecated `datetime.utcnow` in `models.py` (same value), and a new service-session in `aggregator.py`.

| Method and path | Auth | Request / response shape | Refusals | Result |
|---|---|---|---|---|
| GET /layout | read | none / `DashboardLayout` | 403 | CONFIRMED-equal |
| PUT /layout | write | `DashboardLayout` / `{"status":"saved"}` | 403 (write), 422 (body) | CONFIRMED-equal |
| GET /data | read | none / `dict[str, WidgetData]` | 403 | CONFIRMED-equal |
| GET /data/{service_id} | read | none / `WidgetData` | 403; 404 on bad id or "not found" error | CONFIRMED-equal |
| GET /full | read | none / `DashboardResponse` | 403 | CONFIRMED-equal |
| GET /data-subset | read | repeated `widget_id` / `dict[str, WidgetData]`; default `[]` became `None` and `set(widget_id or ())`, same empty result | 403 | CONFIRMED-equal |
| GET /widgets | read | none / `list[WidgetListItem]` | 403 | DIFFERS: same shape, but the registry module map lives in `arbora/gateway/registry.py`. The set of widget types is not compared in any test (row R001.8) |
| GET /health | none | none / health report | none (always 200) | CONFIRMED-equal |
| GET /discover | read | none / `DashboardLayout` | 403 | CONFIRMED-equal |
| GET /daemon/status | read | none / daemon status dict | 403 | DIFFERS: now `arbora.gateway.daemon.daemon_status`; the module was refactored and its key set is not pinned (row R001.5) |
| GET /daemon/shards | read | none / shard topology dict | 403 | DIFFERS: same wire; still imports `agent_utilities.knowledge_graph.core.shard_topology`, an internal module (row R001.6) |
| POST /daemon/start | write | none / daemon status dict | 403 | DIFFERS: same as /daemon/status (row R001.5) |
| POST /hydrate/{source} | write | none / hydration result dict | 403, 422 bad source, 500 no engine, 400 `ValueError`, 500 sanitized | DIFFERS: refusal codes equal. Engine and hydration come from AU internal modules (row R001.7) |
| POST /hydrate | write | none / hydration result dict | 403, 500 no engine, 500 sanitized | DIFFERS: same (row R001.7) |
| GET /hydration-status | read | none / status dict | 403 | DIFFERS: same (row R001.7) |

No route is missing. The capability resolver still imports internal meristem modules core.config and security.identity. This dependency difference belongs to R001.9. Decision: use the engine client session and source-sync methods required by ARBORA-HOST-R002 for shard, hydration, and active-engine state. Do not add another meristem public API export. Row R001.6 first tests whether the installed client exposes these methods. If not, block that row on the engine client owner. Keep present imports until then.

##### Live Artifacts routes (RETIRED, ARBORA-OPS-R040 to R040.10)

The gateway routes, ports and meristem exports are retired with no code left behind. `ARBORA-OPS-R881` serves artifact create, get and refresh as registry operations, and the boundary forbids importing the meristem store.

### Run read operations

#### Model and owner boundaries

`ARBORA-OPS-R021.4.1` through `.6` define the producer contract for both clients.
The `runs` module, models, adapter and registry entries do not exist in current main.
Arbora must authenticate, route and project reads. It must not collect counters, select configuration or compute aggregates.

[EG orchestration vocabulary](https://github.com/Knuckles-Team/medulla/tree/main/specs/orchestration-vocabulary) owns the trace and query contracts.
[AU harness evolution](https://github.com/Knuckles-Team/agent-utilities/tree/main/specs/harness-evolution) owns run mechanisms.
`MEDULLA-ORCH-VOCAB-R009.15` through `.17` own validated ingestion and readback.
Those rows prove graph readback; they do not promise a dedicated `get_run_summary` engine method.
The adapter must use a published engine client contract. Missing client support blocks implementation, not the entire operation registry.

#### Explicit per-run mapping

Arbora wire and generated client models must use the snake_case fields below.
Views must consume those fields without reading RDF names or guessing aliases.

| Engine source | Arbora `runs.get` field | View meaning |
|---|---|---|
| `terminationReason`, `MEDULLA-ORCH-VOCAB-R009.1` | `termination_reason` | Recorded terminal reason |
| `peakContextTokens`, `MEDULLA-ORCH-VOCAB-R009.2` | `peak_context_tokens` | Peak tokens, not current occupancy |
| `contextBudgetTokens`, `MEDULLA-ORCH-VOCAB-R009.3` | `context_budget_tokens` | Run context budget |
| `costUsd`, `MEDULLA-ORCH-VOCAB-R009.8` | `cost_usd` | This run's cost in USD |
| `appliedHarnessConfig`, `MEDULLA-ORCH-VOCAB-R009.9` | `harness_config_ref`, `harness_config` | Committed decision reference and authorized projection |
| AU `PlanState` | `current_plan` | Separate run-state snapshot described below |

The applied configuration must resolve the recorded decision edge under the same caller authority.
`harness_config` projects `context_policy`, `plan_scaffold` and `action_space`; it must not recompute the current configuration.
Missing values must remain null with explicit availability metadata. A measured zero must remain zero.
The adapter must reject malformed producer values rather than silently coerce them.

#### Aggregate semantics

`RunMetricsParams` selects optional `model_profile_ref`, `task_class` and a bounded time window.
The engine must apply filters before aggregation. Arbora must preserve the engine's grouping keys and evidence.
`MEDULLA-ORCH-VOCAB-R010` defines solved as `final_answer` with `evaluationScore` equal to 1.0.
`MEDULLA-ORCH-VOCAB-R010.1` supplies `success_rate`; `.3` supplies `overflow_rate`, grouped by model and task class.
`.2` supplies `cost_per_solved_task_usd`, grouped by model, task class and applied configuration reference.
The numerator includes costs from all traces; the denominator includes solved traces only.
Zero solved traces must yield null cost and explicit abstention, never zero, infinity or a mean per run.
The ambiguous `cost_per_task_usd` name must not enter this unimplemented API.
The result must keep different query groupings separate. Arbora must not broadcast pair-level rates onto configuration groups.
Any `run_count` must come from the engine for the same filter and grouping, never a client-side count.
`cost_usd` belongs only to `runs.get`; aggregate cost must never populate that per-run field.

#### Current-plan read boundary

`ARBORA-OPS-R021.4.5` must expose `current_plan` as a read-only projection with explicit availability.
A present snapshot must contain `run_id`, a producer revision, observation time, and ordered `items`.
Items preserve AU `PlanItem.text` and status: `pending`, `in_progress`, or `done`.
An empty available item list differs from an unavailable snapshot.
The producer must bind the snapshot to the requested run and caller authority.
Arbora must reject mismatched runs, malformed items and regressing revisions within one reader session.
Unavailable, expired or inaccessible state must carry no items and must not appear current.
The producer must define expiry and revision semantics before Arbora accepts a snapshot as current.

The owning harness rows own mutable scaffold state and injection outside stored history.
They specify no public snapshot export, authority binding, revision or expiry contract today.
The AU owner must extend R014 with that public read contract before this projection becomes available.
Arbora must not invent an AU method, persist the scaffold, or reconstruct it from stored messages.
Any durable graph projection needs an Medulla-owned contract first; R009 does not supply one.
`runs.get` may return trace fields while `current_plan` remains explicitly unavailable.
Clients must offer no plan mutation control. This read contract does not move harness or engine responsibilities.

#### Wiring and evidence

REST `POST /api/v1/ops/{op_id}` and MCP must enter the existing invoke pipeline under `ARBORA-OPS-R009`.
`handle_runs_get` and `handle_runs_metrics` must resolve `run_trace_reader` through `bound_service`.
`arbora/api/ops/retrieval.py:81` supplies the existing service-binding pattern.
`arbora/api/ops/registry_factory.py` supplies registration; `ARBORA-OPS-R025` owns generated artifacts.
Planned tests must enter those served surfaces, verify authority propagation, and observe the engine result or refusal.
A protocol import or mocked handler alone must not count as served evidence.

### ARBORA-OPS-R042 content screening and redaction

Data flow: POST route (arbora/api/http/routes.py:127) → `invoke` (arbora/api/invoke/pipeline.py:810) → screen → effect → redactor → response and trace.

Types: `ContentScreenVerdict`, `ScreenFinding` (class, span, rule id), `ContentOrigin`. The screen attaches in `invoke` after argument validation and before the effect; the redactor attaches after the effect. Failure behavior: quarantine returns a typed refusal, and a redactor error withholds the response.

Reused: the body bound at arbora/api/http/routes.py:42 and the `OpError` refusal path. New: the screen, the redactor and the origin tag.

Decision: one screen inside the single pipeline boundary. Rejected alternative: per-route filters, which a new route may skip.

Cross-repository: engine memory-write refusal, owner prefix `EG`, contract name memory write origin.

### Policy lifecycle operations that guard plans (ARBORA-OPS-R050)

Data flow starts with `policy.create` over POST /api/v1/ops/{op_id}. It calls `_base_authority` (arbora/api/invoke/pipeline.py:208), then `_policy` (:198). Next, `PolicyAuthority.authorize` (arbora/control_plane/policy/repository.py:179) produces the audit record.

Types: `PolicyEntity`, `ConstitutionSource`, `PolicyChange`. Failure: `POLICY_DENIED` or `POLICY_UNAVAILABLE`, never a partial change.

Existing code: arbora/control_plane/runs/engine_policy.py (`EngineRunPolicy`); arbora/control_plane/policy/models.py:203; arbora/api/ops/policy.py:36; arbora/api/invoke/pipeline.py:198, :208, :218. The local `PolicyAuthority` is deleted; run admission decides through the engine.

Decision: Arbora serves the operation and admits plans, and the engine decides violation. Rejected: a policy evaluator inside Arbora, which duplicates engine decisions. Cross-repository: MEDULLA-DECISION-ENGINE-R001 owns policy decisions; Arbora owns authenticated operation admission and transport. Clause interpretation requires a published engine producer contract, not an AU policy evaluator.

### Scoped security-evaluation operation (ARBORA-OPS-R051)

Data flow starts with `security.evaluate` over POST /api/v1/ops/{op_id}. `_effect` (arbora/api/invoke/pipeline.py:218) checks verified target authorization before calling new public EG selection/verdict adapters (MEDULLA-DECISION-ENGINE-R001/R138). The AU harness executes admitted probes. The engine returns the verdict, which is recorded in the audit record. Runtime limits and trace commits use MEDULLA-DECISION-ENGINE-R133; Decide itself remains read-only.

Types: `EvaluationGoal`, `EvaluationCatalog`, `EvaluationScope`, `Finding`. Failure: `SUBJECT_ACCESS_DENIED` before any attack runs.

Existing code: arbora/security/security_policy_middleware.py:52; arbora/api/ops/registry_factory.py. Reachable today: no. Search terms used: red team, attack, scorer, jailbreak, target scope.

Decision: EG owns catalog facts, selection and probe verdicts (MEDULLA-DECISION-ENGINE-R001/R138). AU executes the selected probes. Arbora admits by scope and serves the result. Reuse this R051 consumer instead of adding another security-evaluation rollup. Missing engine ports remain unavailable.

### Authorization-segmented virtual schema projections (ARBORA-OPS-R052)

Data flow: `query.projections` over POST /api/v1/ops/{op_id} -> `build_operation_runtime` (arbora/api/invoke/bootstrap.py:167) -> `scope_covers` -> audit record.

Types: `SchemaProjection`. Failure: `SUBJECT_ACCESS_DENIED` or `UNAVAILABLE`.

Existing code: arbora/api/ops/_common.py:106; arbora/api/http/openapi.py:1; arbora/control_plane/agents/repository.py:81. Reachable today: no for projections. Search terms used: virtual schema, schema_context, projection, authorization boundary.

Decision: Arbora filters by the caller's verified grants over engine labels. Rejected: Arbora-side boundary inference. Cross-repository: MEDULLA-IDENTITY-R001, MEDULLA-FEDERATED-QUERY-R001; ARBORA-DATA-MARKET-R005 owns schema_context.

Caller-visible responses, counts, refusal details, traces and audit views reveal no uncovered projection, including indirectly through a withheld count. Such counts may exist only in a separately authorized operator audit that the denied caller cannot read. Served acceptance holds visible projections fixed while varying hidden projections. It checks that caller-visible fields stay unchanged. The denied caller's operator-audit read must refuse without count leakage. The separately authorized operator must be permitted to inspect the count.

### Bounded interaction space (ARBORA-OPS-R053)

Data flow: `retrieval.space` over POST /api/v1/ops/{op_id} -> `EngineRetriever` (arbora/api/ops/retrieval_space.py) -> engine retrieval -> audit record.

Types: `InteractionSpace`, `CorpusBoundary`, `QueryDirectory`. Failure: `LOAD_CAP_EXCEEDED`, `INVALID_ARGUMENT`, `UNAVAILABLE`.

Existing code: arbora/api/ops/retrieval.py:60, :77; arbora/api/ops/retrieval_space.py (`EngineRetriever`). The local `control_plane/retrieval` package is deleted. Reachable today: yes. Search terms used: bm25, top_k, interaction space, working dir, corpus.

Decision: the engine ranks and Arbora bounds the space. Rejected: returning ranked snippets only. Cross-repository: MEDULLA-FEDERATED-QUERY-R001 supplies query results, MEDULLA-DECISION-ENGINE-R029 chooses retrieval plans, MEDULLA-DECISION-ENGINE-R137 supplies context limits, and SCION-CONNECTOR-CONTROL-R005 supplies connector ingestion. AU executes engine-directed exploration.

### Versioned memory files (ARBORA-OPS-R024.4)

#### Producer and existing boundary

[MEDULLA-DURABLE-KERNEL-R085](https://github.com/Knuckles-Team/medulla/tree/c0b952776129fd509b9f87b411a298593c2591ec/specs/durable-graph-kernel) owns authoritative content, versions, conflicts and sync evidence.
R085 is a producer definition. Its merge does not establish runtime availability.
R084.3, R084.4 and R084.6 remain concurrency prerequisites, not a file-sync contract.
Arbora owns hosted file projection, authenticated serving and materialization acknowledgments.
AU remains an Medulla-driven harness. WebUI displays returned state and submits edits.

Current `arbora/api/ops/memory.py` defines tenant-scoped generic `memory.read` and `memory.write` through `MemoryStore`.
`handle_memory_read` at line 65 and `handle_memory_write` at line 74 resolve the existing `memory_store` binding.
The current models contain no revisions, conflict retention, cursors or materialization evidence.
Extend that module and service binding; do not add another authoritative store or reinterpret generic writes as versioned saves.
Existing R024.4 evidence covers the generic operations only. Each new child requires independent acceptance.

#### Proposed Arbora operation contracts

These IDs define the Arbora consumer contract; they are not registered runtime capabilities yet.
All calls use `POST /api/v1/ops/{op_id}` and the corresponding resident MCP verb.

| Proposed operation | Parameters and result | Producer | Scope |
|---|---|---|---|
| `memory.files.read` | Document ID and optional exact revision; authorized snapshot, sync state and conflict references | `ReadMemorySnapshot`, R085.1/.2/.4 | `memory:read` |
| `memory.files.list` | Optional kind, limit 1–100 and opaque cursor; metadata-only page and next cursor | `ListMemorySnapshots`, R085.1/.2/.4 | `memory:read` |
| `memory.files.save` | Generated submit or resolve action with its exact precondition and content; generated tagged outcome | `SyncMemorySnapshot`, R085.1/.3/.4 | `memory:write` |

The scope names already exist for generic memory operations. Generated EG scope admission remains mandatory under R006.
The adapter must preserve generated field names and tagged variants without a second permissive schema.
Creation must use EG's explicit absent-head precondition. Missing expected revision must never mean unconditional overwrite.
An update binds expected revision, expected digest, exact UTF-8 bytes and candidate digest.
Resolve also binds the retained conflict and current accepted revision.
Arbora must not normalize newlines or recompute the engine's conflict decision.
R085.1 bounds content to 1 MiB, document IDs to 256 bytes and logical paths to 1024 bytes.
Arbora must enforce body bounds before allocation or effects and preserve stricter serving limits explicitly.
Kinds are observations, reflections, profile and active_context.
Cursor scope, ordering, authorization and expiry remain EG decisions under R085.2.
The client must restart pagination after a refused cursor, never silently combine different snapshots.

#### Tagged outcomes and non-disclosure

Preserve EG's applied, observation_retained, conflict_retained, materialization_acknowledged and refused variants.
There must be no shared accepted-head field outside the authorized variants.
Refused contains only a registered error code and request-local correlation identity.
It must contain no head, existence, revision, digest, conflict reference or stored receipt.
Denied existing, absent and refused creation responses must have the same caller-visible shape and disclosure.
`ARBORA-OPS-R010` envelope mapping must not add result-derived metadata to a refusal.
Caller-visible logs, status views and error details must not recover withheld metadata.

An authorized stale save may return conflict_retained only after EG durably retains both versions under R085.3 and R085.7.
That outcome is not an authorization refusal and must not become a generic error that loses its content references.
Arbora must preserve accepted and submitted contents, digests and provenance in authorized hosted conflict artifacts.
The accepted head remains unchanged. Storage failure must not claim conflict retention or successful materialization.
Only an authorized exact-head resolve may change that head.
EG controls retention and named holders; hosted artifact deletion must not release engine history independently.

#### Hosted files and observation-generation acknowledgments

A new host adapter must project snapshots under a configured hosted-memory root.
The root and capability wiring attach beside `build_operation_runtime` at `arbora/api/invoke/bootstrap.py:167`.
Use validated logical paths below that root; reject absolute paths, traversal, duplicate paths and symlink escapes.
Host paths are private implementation details, never engine paths or caller-controlled authority.
Write through an atomic replacement that preserves unobserved local edits; do not overwrite concurrent edits silently.
The host must durably submit an observed edit through EG observe_file before replacing its contents.
Unobserved or pending edits must block replacement until the engine admits their treatment.
A failed observation or retention request must preserve the local file and withhold acknowledgment.

The materializer reads the authorized snapshot and observation_generation before writing.
It binds graph incarnation, document ID, accepted revision, digest, observation_generation and materialization attempt in the acknowledgment.
Only the verified host materializer may invoke acknowledge_materialization through the same engine-backed port and governed authority path.
Browser save bodies must reject observe_file and acknowledge_materialization actions.
A client assertion or successful filesystem call alone must never establish in_sync.
EG atomically checks both the head and generation under R085.6.
A newer observed edit invalidates an old acknowledgment even if the accepted revision is unchanged.
Pending edits and unresolved conflicts prevent in_sync; missing evidence yields unavailable.
Arbora must display EG's in_sync, graph_ahead, file_ahead, conflict or unavailable without a local competing state machine.
Crash recovery must reread EG evidence and current hosted bytes before retrying materialization or acknowledgment.

#### R009 authority and R013 idempotency alignment

The generated HTTP route must enter `invoke` at `arbora/api/invoke/pipeline.py:810` before calling the memory port.
Use its verified tenant, principal, graph incarnation and policy; request bodies must not replace them.
Recheck access for read, list page, save, conflict artifacts and host acknowledgment.
Use R013 authentication, cookie CSRF checks and idempotency handling without a private bypass route.
Bind mutation identity to the exact action, graph incarnation, document, precondition, bytes and digest.
Bind acknowledgment identity to observation generation and materialization attempt as well.
Same-identity, same-body replay must preserve the original receipt without repeating mutation or file effects.
Same identity with another body must refuse. Replay after revocation must not reveal a cached authorized result.
Arbora journal integration must preserve EG's durable idempotency identity rather than minting another identity on retry.
Existing R009/R013 delivery evidence does not prove these new memory-specific requirements.

#### WebUI consumer mapping

[OVERSTORY-APPS-R031](https://github.com/Knuckles-Team/agent-webui/tree/main/specs/arbora-app-surface) remains the existing presentation owner.
This Arbora change does not edit or deliver WebUI requirements.

| Consumer row | Arbora prerequisite | Required alignment |
|---|---|---|
| OVERSTORY-APPS-R031.2 | R024.4.1–.3 and .6 | `listMemoryFiles` uses memory.files.list; `saveMemoryFile` uses memory.files.save; exact content uses memory.files.read |
| OVERSTORY-APPS-R031.3 | R024.4.2 and .6 | The real Files tab uses registered generated contracts through WebUI's `invoke` in `src/lib/arbora-api/invoke.ts` |
| OVERSTORY-APPS-R031.4 | R024.4.3 and .5 | Display both versions only for authorized conflict_retained; refused contains no versions or head |
| OVERSTORY-APPS-R031.7 | R024.4.4–.6 | Prove two-client conflict, restart readback and generation-bound acknowledgment through real served components |

Producer order is R085 implementation and generated contracts, Arbora port and serving, host materializer, then WebUI consumption.
Missing producer implementation must remain unavailable. Definitions and planned tests must never count as served receipts.

### Owner-bound projections (ARBORA-OPS-R054–R058, R061, R063)

- **R054:** Keep `rlm.benchmark` separate from serving-technique evidence. Add a projection through `arbora/api/ops/registry_factory.py:get_registry` and `arbora/api/invoke/pipeline.py:invoke` only after the harness publishes its producer and receipt.
- **R055:** Bind a read/proposal projection through the shared registry/invoke path only after AU publishes liveness and proposal contracts. No Arbora termination adapter exists.
- **R056:** Keep `decide.commit` unchanged. Add a distinct review projection through the shared registry/invoke path. Wait until EG/AU publish the review operation and evidence contract.
- **R057:** Add no repository-writeback attachment until EG `R094.2/.3/.5/.7` and SDK source-effect/receipt contracts publish. The current Arbora tree has no serializer or served handler.
- **R058:** Use the existing schema-context routes/service for read-only data. Add no table mutation or statistics until WebUI and EG publish their contracts.

#### ARBORA-OPS-R061: run-trace measure projection

1. Bind the Arbora read to the engine `RunMetrics` method with its technique extension (MEDULLA-ORCH-VOCAB-R820.1, R820.1.1). Derive the tenant only from verified caller claims. Pass the `query` (`cost`, `tokens`, `latency`, `score`, `solved`), the `group_by`, the optional window and the `technique`, `arm` and `config_digest` filters. No `RunTraceUsage` or `EvolutionTraceMetrics` method is used.
2. Keep the closed `UsageIndexQuery` and `UsageIndexProjection` models in `arbora/api/ops/usage.py` and the distinct `usage.index.query` port beside `usage.read`. Use the existing `usage:read`, `build_tenant_read_op`, `get_registry` and shared invoke. `runs.metrics` (R021.4.3/.4) serves the same engine method to the run reader.
3. Return the engine answer unchanged. A population that matches nothing or reports no such counter abstains; arbora never turns an abstention into a zero. Arbora does no arithmetic.
4. `evolution.proposals.metrics` (R059) is three of these queries over one filter. Served proof compares each answer with an independent ledger and exercises the pin-lag, foreign-tenant, abstention and malformed-answer refusals.

#### ARBORA-OPS-R063: retrieval evaluation and context projection

1. Bind the MEDULLA-DECISION-ENGINE-R100.100 DecisionEval ranking receipt. Map RetrievalRankingSubmit to RetrievalRankingV1. Map Method::RetrievalContextSearch to RetrievalContextSearchV1. Do not derive quality from retrieval.search or local RRF.
2. Extend arbora/api/ops/retrieval.py with closed evaluation, comparison, and context models. Register retrieval.evaluation.compare and retrieval.context.search. Use existing build_read_op, memory:read, registry factory, and shared invoke for HTTP/MCP.
3. Require identical corpus, complete label-set revision/digest, query-set ID/revision/digest, evaluator revision, k, and query inputs across algorithms. Pin each algorithm's settings digest to its own registered configuration. Preserve producer metrics and result digests. For hits_at_k, use the full identically labeled query set as denominator. Count a query when any relevant result appears in top k. Preserve half-open UTF-8 offsets into original stored text. Bind query/index/authorization revisions and a snapshot cursor. Limit responses to 100 spans and 8 KiB each. If indexing normalizes text, preserve a separate NFC digest and validate its byte map to original text.
4. Align WebUI TryItPanel.tsx under OVERSTORY-APPS-R001.1.1-.6. Served proof checks two-algorithm metrics and identical inputs. It tests hostile-source escaping before highlighting and preserves original byte spans. It also checks Unicode slicing, authorization, staleness, missing labels, invalid maps, and limits. This remains planned work, not runtime delivery.

### Additional owner requirements

- `ARBORA-OPS-R024.1.1`: Plan the owner work and dependencies defined in requirements.md.
- `ARBORA-OPS-R022.3`: Plan the owner work and dependencies defined in requirements.md.
- `ARBORA-OPS-R022.4`: Plan the owner work and dependencies defined in requirements.md.
- `ARBORA-OPS-R053.7`: Plan the owner work and dependencies defined in requirements.md.
- `ARBORA-OPS-R021.2.1.1`: Plan the owner work and dependencies defined in requirements.md.
- `ARBORA-OPS-R050.2.1`: Plan the owner work and dependencies defined in requirements.md.
- `ARBORA-OPS-R009.1`: Plan the owner work and dependencies defined in requirements.md.
- `ARBORA-OPS-R053.8`: Plan the owner work and dependencies defined in requirements.md.
- `ARBORA-OPS-R059`: Plan the owner work and dependencies defined in requirements.md.
- `ARBORA-OPS-R060`: Plan the owner work and dependencies defined in requirements.md.
- `ARBORA-OPS-R062`: Plan the owner work and dependencies defined in requirements.md.
- `ARBORA-OPS-R064`: Plan the owner work and dependencies defined in requirements.md.
- `ARBORA-OPS-R065`: Plan the owner work and dependencies defined in requirements.md.
- `ARBORA-OPS-R066`: Plan the owner work and dependencies defined in requirements.md.

### Projection bindings and producer prerequisites (R059, R060, R062, R064–R066)

These operation names and schemas are proposed contracts. No new operation is registered by this specification change.
All six projections reuse the current authenticated invocation path.
HTTP enters `arbora/api/http/routes.py:make_endpoint` at line 96.
MCP enters `arbora/api/mcp/verbs.py:dispatch_verb` at line 377 and `_invoke_and_render` at line 259.
Both reach `arbora/api/invoke/pipeline.py:invoke` at line 810.
Register approved declarations in `arbora/api/ops/registry_factory.py:get_registry` at line 16.
Bind verified caller authority before producer access; client-supplied tenant fields cannot select authority.
Derive scopes from the published EG contract. Missing scope or owner method keeps the operation unavailable.
A proposed method name below describes an owner specification, not an existing runtime export.

#### R059: evolution metrics

Extend `arbora/api/ops/usage.py:operations` and its composed reader for `evolution.proposals.metrics`.
The producer is `MEDULLA-ORCH-VOCAB-R010.100`, proposed `Method::EvolutionTraceMetrics` and `EvolutionTraceMetricsV1`.
Preserve proposal, prompt, metric-window, metric, progress, and trace IDs, revisions, and digests.
Preserve ordered trace references, missing IDs, measured/unknown states, units, and partial coverage.
Missing traces never become zero; trace counts and calibration never substitute for AU progress.
The AU progress-to-ordered-run producer schema remains unassigned. Its publication blocks positive served acceptance.
Map the result to OVERSTORY-APPS-R004.7 without joining or authoring progress in the browser or host.
Planned proof: `tests/api/test_evolution_metrics_served.py::test_proposal_metrics_preserve_owner_join_and_denial`.
Independently read two stored traces, their metrics, and AU progress through authenticated HTTP and MCP.
Refuse stale windows, changed digests, unknown prompt revisions, and foreign tenants without data disclosure.

#### R060: harness sessions

Extend the existing usage reader and registry for manifest, discovery, browse, search, and cost projections.
SCION-SOURCE-INGEST-R013 owns `connector-sync --once` and the complete source-operation manifest.
MEDULLA-ORCH-VOCAB-R009.101 specifies `Method::SearchHarnessSessions` over the `IndexHarnessSessionBatch` projection.
Session costs use MEDULLA-ORCH-VOCAB-R010.101 accounting, currency, and coverage semantics.
Arbora reads those authorities; it cannot create another session index or author a supported-source list.
Require a complete owner-approved manifest with source operations, revisions, authority, cursor forms, and coverage.
That manifest remains an external prerequisite; do not infer supported harnesses from example fixtures.
Use page sizes from 1 through 100 and preserve the producer's snapshot-bound cursor.
Bind manifest and sync receipt digests, indexed revision, source identity, missing sources, and explicit refusal states.
Return unavailable sources in coverage without revealing their protected session metadata.
Planned proof: `tests/api/test_sessions_served.py::test_full_manifest_sessions_and_costs_survive_restart`.
Exercise two available sources and a third unavailable source through HTTP, MCP, and OVERSTORY-APPS-R006.4.
Check independent trace readback, replay, restart, cursor paging, cost units, unknown prices, and cross-tenant refusal.

#### R062: graph changes

MEDULLA-DURABLE-KERNEL-R043.100 specifies `Method::OpenGraphSnapshot` and `Method::ReadGraphChanges`.
Extend the composed read operations in `arbora/api/ops/memory.py:operations` for feed and recovery projection.
Preserve graph incarnation, committed revision, event identity, visibility revision, snapshot digest, and high-water cursor.
Use producer page sizes from 1 through 256 and the 24-hour retention contract.
Reauthorize every page and reconnect. Expiry returns typed recovery; revocation stops protected delivery.
The existing registry does not supply a graph-feed transport adapter. Its authenticated bounded adapter remains required.
Do not substitute `arbora/gateway/fleet_events.py`, which reports fleet events rather than committed graph changes.

The proposed `graph-visible-v1` profile uses two browsers and 10,000 nodes with 20,000 edges.
Two writers each commit five updates per second for 60 seconds after a 10-second warm-up.
Measure 600 updates from durable acknowledgement to both authorized browsers applying the corresponding revision.
Use synchronized measurement timestamps and record clock uncertainty; uncertainty above 10 ms invalidates qualification.
Require nearest-rank p95 at most 2,000 ms for each browser and no missing final revision.
The EG feed's separate 1,000 ms boundary ends at authorized feed read, not browser application.
OVERSTORY-APPS-R030.8 owns readable-layout and interaction limits; their declaration and evidence remain separate prerequisites.
Planned proof: `tests/api/test_graph_changes_served.py::test_two_clients_recover_and_reauthorize_committed_feed`.
Exercise concurrent writes, duplicates, delayed/reordered events, gaps, expiry, reconnect, and revocation.
A missing profile, measurement, adapter, or owner binding cannot produce a passing latency result.

#### R064: viewport queries

Extend `arbora/api/ops/retrieval.py:operations` with viewport and selection handlers using its composed EG reader.
MEDULLA-FEDERATED-QUERY-R081.103 owns `ViewportQueryV1` through `Method::UnifiedQuery` and `Method::ResolveViewportSelection`.
Preserve its scatter/line formulas, typed axes, source/index/viewport revisions, policy digest, and closed selection union.
Pixel dimensions range from 1 through 4096; the requested byte ceiling ranges from 1 through 16777216.
Apply the producer's effective serialized-response ceiling and bin formulas. Do not invent a host decimator.
Refuse ceilings too small for the mandatory envelope, stale indexes, invalid selections, and exceeded limits before usable output.
Planned proof: `tests/api/test_viewport_served.py::test_billion_point_viewport_keeps_bins_selection_and_byte_bounds`.
Enter HTTP and MCP with scatter and line requests against a declared billion-point indexed source.
Independently inspect serialized bytes and bin counts. Check pan, zoom, selection, gaps, and stale-token refusal with OVERSTORY-APPS-R001.2.

#### R065: meetings

Extend the composed operation declarations in `arbora/api/ops/memory.py:operations` for transcript and summary reads.
Route provider effects through the existing invocation policy and receipt boundary, never through a read handler.
SCION-SOURCE-INGEST-R014 owns ordered transcript transport and selected provider dispatch.
MEDULLA-MEDIA-VOCAB-R001.101 specifies `Method::MeetingTranscriptRevision`, `MeetingSummaryContextV1`, and `CommitMeetingSummaryV1`.
MERISTEM-HARNESS-CYCLE-R068 owns provider admission, retry/attempt accounting, and disabled-provider refusal.
The SDK meeting operation and AU receipt contract remain unbound; single-shot dictation cannot satisfy them.
Preserve segment sequence, correction and finalization revisions, transcript digest, and selected local/hosted provider identity.
Summary context requires at most 128 spans, 16384 bytes per segment, and 8192 tokens under the EG limit policy.
Only the current complete finalized transcript permits summary effects. Corrections stale older summaries.
Missing admission or a disabled local provider cannot trigger hosted fallback.
Planned proof: `tests/api/test_meeting_served.py::test_corrected_final_transcript_binds_selected_summary_provider`.
Exercise partial segments, gaps, corrections, exact replay, finalization, and both admitted execution classes with OVERSTORY-APPS-R001.5.
Check independent provenance readback and zero provider calls for stale revisions or denied capture/egress.

#### R066: bookmarks

Extend `arbora/api/ops/retrieval.py:operations` with search, relationship, and bounded export projections.
MEDULLA-MEDIA-VOCAB-R001.102 specifies `Method::BookmarkSemanticSearch` and `Method::BookmarkRelations`.
SCION-SOURCE-INGEST-R005.7 through R005.12 owns ingestion into the existing SourceIngest/ChangeEnvelope path.
Use one authorized snapshot for search, relationships, and CSV/JSON export consumed by OVERSTORY-APPS-R001.6.
Require at most 100 hits, 500 relationships, and 1048576 serialized response bytes under the EG query limit policy.
Preserve receipt, source, index, query, authorization, snapshot, and limit-policy digests and explicit unknown metadata.
An expired snapshot or exceeded bound refuses; export cannot silently switch revisions or truncate success.
Escape spreadsheet-formula-like CSV cells; never retrieve imported links or execute imported instructions.
Planned proof: `tests/api/test_bookmarks_served.py::test_search_relationships_and_exports_share_authorized_snapshot`.
Independently compare search and relationships with downloaded CSV/JSON records, digests, and provenance.
Denied bookmarks and relationships must be absent from every response, count, and export.

All named proofs in this section are planned and have not run.
They require the corresponding owner contracts and real authenticated HTTP, MCP, and browser consumer paths.
This section grants no delivery or runtime evidence.

References: [EG orchestration](https://github.com/Knuckles-Team/medulla/blob/88572345d7aa8bcc7cad40904f35e2411c701243/specs/orchestration-vocabulary/spec.md), [EG durable kernel](https://github.com/Knuckles-Team/medulla/blob/88572345d7aa8bcc7cad40904f35e2411c701243/specs/durable-graph-kernel/spec.md), [EG query](https://github.com/Knuckles-Team/medulla/blob/88572345d7aa8bcc7cad40904f35e2411c701243/specs/federated-query-and-reasoning/spec.md), [EG media](https://github.com/Knuckles-Team/medulla/blob/88572345d7aa8bcc7cad40904f35e2411c701243/specs/media-and-personal-vocabulary/spec.md), [SDK ingest](https://github.com/Knuckles-Team/agent-connector-sdk/blob/a0f78fefbb486e4c7d97e608462cf5847a46bc7d/specs/SCION-SOURCE-INGEST/spec.md).

#### 2026-10-16: Generated Python invocation boundary

R025.1 extends the existing scripts/gen_api.py emitter. Validate operation IDs
against its packaged registry before transport. Compare every response digest
with the generated registry identity before returning the envelope. Preserve
matching refusal details. Full R025 still requires deterministic generation from
a compatible engine contract and packaged artifacts.

#### 2026-10-16 — Separate deterministic and natural-language queries

`query.uql` remains deterministic under `query:unified`; `query.nl` is the authorized resolver fallback under `query:nl`. The latter binds its inner graph from the verified caller and preserves provider planner-unavailable refusals. No scope is automatically granted. Remaining SQL, search, indexes and analytics acceptance under R018.2 remains deferred.

#### 2026-10-16: R025.2 packaged schema references

Generate each provider schema document once per artifact surface. Registry
snapshots and OpenAPI components reference those documents. Keep the provider
pointers, schema hashes and canonical registry digest unchanged. Resolve packaged
references locally for Python consumers and compatibility checks. Reject missing
resources, invalid pointers and paths outside the generated schema directory.
Preserve all registered operations and resolved schema meaning. Hoist curated
OpenAPI definitions so every local reference resolves.

The wheel includes the registry and shared schema documents. Acceptance covers
clean installed-wheel use, missing and unsafe references, deterministic generation
and equality of resolved schemas. This proof does not establish a live server.

#### 2026-10-17: R025.2 canonical client and OpenAPI schemas

Share schema reference resolution between generation and the installed client.
Keep the generic transport invoker as one runtime source. Generate only its
operation identifiers and registry identity. Reuse identical curated OpenAPI
schemas through component references. Preserve resolved schemas, provider hashes,
registry identity and installed-wheel behavior. Validate reference closure and
scanner acceptance without exclusions or reduced thresholds.

Run the canonical hosted scanner for generator, generated artifact and scanner
workflow changes in pull requests. Keep publication limited to release tags.

### Parity composed operations (operations 801 to 842)

Each row composes served `eg.<domain>.<Method>` operations (see `arbora/api/registry/eg_binding.py`) into one operation or skill for a named consumer. No row adds an engine method. Writes go through the governed change path and carry `Confirm.PLAN`.

| Row | Operation | Engine methods | Consumer |
|---|---|---|---|
| `composed operation 801` | `graph.nodes.list` | `eg.graph.GetNodesByLabel`, `eg.graph.GetNodeProperties`, `eg.graph.GetEdgesPage`, `eg.graph.GetNeighbors` | agent-webui graph browser (`/graph/nodes`, `/graph/relationships`) |
| `composed operation 802` | `graph.view.read` | `eg.graph.GetSubgraph`, `eg.graph.SummariesAtLevel`, `eg.graph.SummaryChildren`, `eg.compute.ClusterHierarchyClusters`, `eg.compute.ClusterHierarchyExpand`, `eg.ingestion.Viz` | agent-webui graph 3D and level-of-detail view (`/graph/graph3d*`, `/graph/viz/*`) |
| `composed operation 803` | `graph.stats.read` | `eg.graph.NodeCount`, `eg.graph.EdgeCount`, `eg.graph.Metrics`, `eg.cluster.ListGraphs` | agent-webui graph statistics (`/graph/stats`) |
| `composed operation 804` | `graph.schema.read` | `eg.reasoning.GraphSchema`, `eg.reasoning.GraphSchemaList`, `eg.reasoning.GraphSchemaClasses`, `eg.reasoning.OntologyInspect` | agent-webui graph schema (`/graph/node-types`) |
| `composed operation 805` | `graph.edges.write` | `eg.graph.AddEdge`, `eg.graph.RemoveEdge`, `eg.graph.SupersedeEdge`, `eg.security.GovernedChange` | agent-webui graph links (`/graph/link`) |
| `composed operation 806` | `graph.impact.read` | `eg.compute.GetBlastRadius`, `eg.compute.GetShortestPath`, `eg.graph.GetNeighbors`, `eg.compute.PageRank` | agent-webui impact analysis (`/graph/impact/{symbol}`) |
| `composed operation 807` | `code.context.read` | `eg.query.UnifiedQuery`, `eg.query.Uql`, `eg.compute.GetBlastRadius`, `eg.graph.GetNeighbors`, `eg.graph.GetNodesByLabel` | agent-webui code navigation (`/code/nav`, `/code/instances`); workspace graph_code intent |
| `composed operation 808` | `kb.articles.read`, `kb.articles.write` | `eg.graph.GetNodesByLabel`, `eg.graph.GetNodeProperties`, `eg.graph.AddNode`, `eg.graph.CompareAndSetNodeFields`, `eg.ingestion.SemanticSearch`, `eg.query.GetContentVersion` | agent-webui knowledge bases (`/kb/*`) |
| `composed operation 809` | `sdd.documents.read`, `sdd.documents.write` | `eg.graph.GetNodesByLabel`, `eg.graph.GetNodeProperties`, `eg.graph.AddNode`, `eg.graph.CompareAndSetNodeFields`, `eg.query.GetContentVersion` | agent-webui spec-driven development (`/sdd/*`) |
| `composed operation 810` | `agents.library.list`, `agents.library.write` | `eg.storage.AgentLibrary`, `eg.storage.AgentTemplate`, `eg.storage.AgentComponent`, `eg.storage.AgentGraph` | agent-webui agent library, resources, agent list and info (`/agent-library/*`, `/resources*`, `/agents`, `/info`) |
| `composed operation 811` | `agents.reload` | `eg.storage.AgentLibrary`, `eg.cluster.FleetCatalog` | agent-webui agent reload (`/reload`) |
| `composed operation 812` | `agents.goals.run` | `eg.coordination.SubmitWorkItem`, `eg.coordination.WorkOfferPut`, `eg.coordination.GetWorkItem`, `eg.coordination.CancelWorkItem`, `eg.query.Decide` | agent-webui autonomous goals (`/goals*`) |
| `composed operation 813` | `ops.maintenance.run` | `eg.graph.Maintain`, `eg.graph.Consolidate`, `eg.graph.DecaySweep`, `eg.graph.PruneByLifecycle`, `eg.storage.Backup` | agent-webui graph maintenance (`/maintenance/*`) |
| `composed operation 814` | `ingest.pipeline.run` | `eg.ingestion.SourceIngest`, `eg.ingestion.SourceIngestStatus`, `eg.ingestion.ParseFile`, `eg.ingestion.SemanticIndex` | agent-webui ingestion pipeline (`/pipeline/*`) |
| `composed operation 815` | `prompts.graph.read`, `prompts.graph.write` | `eg.graph.GetNodesByLabel`, `eg.graph.GetNodeProperties`, `eg.graph.AddNode`, `eg.graph.CompareAndSetNodeFields`, `eg.query.GetContentVersion` | agent-webui graph prompts (`/prompts/graph*`) |
| `composed operation 816` | `prompts.library.read` | `eg.storage.AgentLibrary`, `eg.storage.AgentTemplate` | agent-webui prompt library and system prompt (`/prompts*`, `/system`) |
| `composed operation 817` | `fleet.servers.manage` | `eg.cluster.RegisterServer`, `eg.cluster.ListRegisteredServers`, `eg.cluster.FleetCatalog`, `eg.cluster.CatalogAssign`, `eg.cluster.CatalogRemove` | agent-webui MCP server registry (`/mcp/servers*`, `/mcp/server-schema`) |
| `composed operation 818` | `schedule.tasks.read` | `eg.coordination.ListWorkItems`, `eg.coordination.GetWorkItemOutcome`, `eg.storage.TsRange` | agent-webui scheduled tasks (`/cron/calendar`, `/cron/logs`) |
| `composed operation 819` | `workflows.run`, `workflows.write` | `eg.storage.AgentGraph`, `eg.storage.AgentAssemble`, `eg.storage.AgentComponent`, `eg.coordination.SubmitWorkItem`, `eg.graph.GetSubgraph`, `eg.query.GetContentVersion`, `eg.transactions.BatchUpdate` | agent-webui workflows (`/workflows*`); MEDULLA-CQ-ORCH-R006; process-model connectors |
| `composed operation 820` | `ontology.objects.read`, `ontology.objects.write` | `eg.reasoning.GraphSchemaClasses`, `eg.reasoning.OntologyInspect`, `eg.reasoning.ShaclValidate`, `eg.graph.GetNodesByLabel`, `eg.graph.AddNode`, `eg.transactions.BatchUpdate` | agent-webui ontology explorer (`/ontology/*`) |
| `composed operation 821` | `markets.signals.read` | `eg.compute.FinanceForensicReport`, `eg.compute.FinanceBrierScore`, `eg.compute.FinanceKellyFraction`, `eg.graph.GetNodesByLabel`, `eg.graph.GetNodes` | agent-webui markets app (`/api/apps/markets/*`) |
| `composed operation 822` | `identity.verify` | `eg.security.GetIdentity`, `eg.security.CheckAccess`, `eg.security.Identity` | agent-webui identity gate (verifies tokens locally until this is served) |
| `composed operation 823` | `decide.claims.reconcile`, `decide.claims.explain` | `eg.graph.Reconcile`, `eg.query.ResolveConflict`, `eg.query.ExplainEvidence`, `eg.query.ExplainBelief`, `eg.query.EpistemicStatus`, `eg.coordination.GapUpsert`, `eg.coordination.GapTransition` | evolution flywheel (research-scanner, agent-utilities-evolution) |
| `composed operation 824` | `decide.promotion.submit` | `eg.graph.PolicyEvolution`, `eg.security.GovernedChange`, `eg.storage.DecisionCommit`, `eg.query.Decide`, `eg.coordination.SubmitWorkItem` | evolution flywheel promotion gate; agent control plane |
| `composed operation 825` | `feedback.corrections.record` | `eg.security.GovernedChange`, `eg.storage.DecisionCommit`, `eg.transactions.BatchUpdate`, `eg.graph.AddNode` | graph_feedback intent (workspace delegate-first loop) |
| `composed operation 826` | `remediation.playbooks.route` | `eg.messaging.CepSubscribe`, `eg.messaging.CepPoll`, `eg.messaging.RegisterTrigger`, `eg.messaging.FiredTriggers`, `eg.query.Decide`, `eg.coordination.WorkOfferPut`, `eg.coordination.GapUpsert` | service-health goal; messaging-channel incident replies |
| `composed operation 827` | `skill:comparative-analysis` | `eg.ingestion.SourceIngest`, `eg.compute.ResolveCandidates`, `eg.compute.Vf2SubgraphMatch`, `eg.compute.ComputeSimilarityEdges`, `eg.coordination.GapUpsert`, `eg.graph.AddNode`, `eg.ingestion.SemanticSearch` | comparative-analysis skill; research-scanner |
| `composed operation 828` | `usage.read`, `usage.price_catalog.write` | `eg.storage.TsDefineSeries`, `eg.storage.TsAppend`, `eg.storage.TsRange`, `eg.storage.TsWindow`, `eg.graph.AddNode`, `eg.query.Uql` | dashboard usage and cost views; usage importers |
| `composed operation 829` | `incidents.record`, `incidents.read` | `eg.messaging.CepSubscribe`, `eg.messaging.CepPoll`, `eg.messaging.RegisterTrigger`, `eg.messaging.FiredTriggers`, `eg.graph.AddNode`, `eg.graph.CompareAndSetNodeFields`, `eg.compute.MineRootCause` | arbora incident routes; service-health goal |
| `composed operation 830` | `access.graph_ownership.infer`, `access.graph_ownership.apply` | `eg.security.RbacAdmin`, `eg.security.GovernedChange`, `eg.security.CheckAccess`, `eg.security.GetIdentity`, `eg.reasoning.GraphSchemaList`, `eg.cluster.ListGraphs` | agent-webui graph admission; governance tools |
| `composed operation 831` | `retrieval.search` | `eg.query.NlQuery`, `eg.ingestion.SemanticSearch`, `eg.ingestion.SemanticIndex`, `eg.graph.GetNeighborsBatch`, `eg.graph.GetSubgraph`, `eg.query.UnifiedQuery`, `eg.compute.CommunityDetection`, `eg.compute.ClusterHierarchyExpand`, `eg.graph.GetNodesByLabel`, `eg.reasoning.Sparql` | served `retrieval.search`; agent-webui `/graph/search`, `/graph/magma`; messaging recall |
| `composed operation 832` | `query.uql` | `eg.reasoning.ShaclValidate`, `eg.query.Uql`, `eg.query.UnifiedQuery` | orchestration competency (MEDULLA-CQ-ORCH-R004) |
| `composed operation 833` | `ingest.extraction.ground` | `eg.ingestion.ParseFile`, `eg.compute.MatchOntologyTerms`, `eg.transactions.ApplyChangeEnvelopeDrafts`, `eg.reasoning.ShaclValidate`, `eg.reasoning.OntologyInspect` | document and genealogy prose ingest; CQ-XSRC concept grounding |
| `composed operation 834` | `traces.read` | `eg.query.ExplainProvenance`, `eg.query.ExplainProvenanceByIds`, `eg.query.Uql`, `eg.query.UnifiedQuery`, `eg.storage.TsRange`, `eg.storage.TsWindow`, `eg.graph.GetSubgraph` | dashboard trace views; orchestration run-trace review |
| `composed operation 835` | `orchestration.questions.ask` | `eg.storage.AgentAssemble`, `eg.storage.AgentLibrary`, `eg.storage.CapabilityCoverage`, `eg.storage.GuardrailEntailment`, `eg.storage.AgentGraph`, `eg.query.Decide`, `eg.query.ExplainProvenance`, `eg.reasoning.ShaclValidate` | orchestration competency exit gate (questions Q1 to Q8) |
| `composed operation 836` | `placement.plan.read`, `placement.plan.apply` | `eg.cluster.PlacementAdmin`, `eg.cluster.RebalancePlan`, `eg.cluster.RebalanceExecute`, `eg.coordination.UpdateResourceHost`, `eg.coordination.ResourceStatsPage`, `eg.cluster.ClusterMembers` | host placement during deployment and genesis |
| `composed operation 837` | `ingest.repositories.link_owners` | `eg.ingestion.IndexRepository`, `eg.query.UnifiedQuery`, `eg.graph.AddEdge`, `eg.compute.ResolveCandidates` | service-ownership questions; cross-source grounding |
| `composed operation 838` | `ingest.foreign_sources.register`, `ingest.foreign_sources.sync` | `eg.cluster.RegisterForeignSource`, `eg.query.QueryForeignColumns`, `eg.query.GraphQl`, `eg.query.CypherQuery`, `eg.ingestion.SourceIngest`, `eg.transactions.ApplyChangeEnvelopeDrafts`, `eg.messaging.CdcRead` | database, event-stream and document connectors |
| `composed operation 839` | `code.health.sweep` | `eg.ingestion.IndexRepository`, `eg.compute.GetBlastRadius`, `eg.query.UnifiedQuery`, `eg.coordination.GapUpsert` | code-health sweep (dead pathway detection) |
| `composed operation 840` | `ingest.sessions.sync` | `eg.ingestion.SourceIngest`, `eg.transactions.ApplyChangeEnvelopeDrafts`, `eg.ingestion.ParseFile`, `eg.graph.AddNode` | agent session transcript ingest; feed reader intake |
| `composed operation 841` | `ingest.packs.validate` | `eg.storage.ConnectorPack`, `eg.reasoning.ShaclValidate`, `eg.reasoning.OntologyInspect`, `eg.graph.AddNode` | skill library ingest; universal-skills |
| `composed operation 842` | `actions.run` | `eg.graph.ApplyMutation`, `eg.transactions.TxnPlanWriteback`, `eg.storage.WriteBack`, `eg.security.GovernedChange`, `eg.reasoning.ShaclValidate`, `eg.transactions.BeginTxn`, `eg.transactions.Commit` | agent-webui actions |

### ARBORA-OPS-R843 — replaced tool wrappers

The pinned engine contract generates one `eg.<domain>.<Method>` operation per callable method (`ARBORA-OPS-R008`). The wrapper modules in meristem call the same methods through an in-process client. A harness that reaches arbora over MCP or `fleet.call` needs none of them. `ARBORA-OPS-R843.2` records where each remaining module goes.

### Amendment 2026-10-18: SDK current-plan contract adoption

ARBORA-OPS-R021.4.5.1 consumes SCION-CONNECTOR-CONTROL-R070 through the SDK's published package. Replace the local item, snapshot, read and request definitions with the SDK models. Keep the existing caller forwarding, read-only operation, scope, unavailable shape and freshness projection. Regenerate the API registry and check wire compatibility. A real SDK-created read must pass projection; body-supplied tenant or principal must fail before calling the reader.

This migration does not compose a producer, grant run access, choose a run owner, change authentication, or implement runs.get. An absent reader stays unavailable. The release and dependency lock must resolve from PyPI before this consumer change ships. Lease-bound publication remains an EG dependency; the pending run-owner admission policy must not be inferred from worker identity.

The consumer stays on the SDK 0.2 release line for this change. SDK 0.3 changes the default MCP tool surface and requires separate compatibility acceptance. Successful task admission or these DTO tests do not prove live tool execution. The reported agents.run refusal for an unavailable native tool remains a separate served acceptance requirement.

### Web research operation (R067)

`research.web` is one served operation. It composes owners; it decides nothing. The engine answers the search as a virtual source (`MEDULLA-UNIFIED-DATA-PLANE-R038.7.7`). The engine selects the pages (`MEDULLA-DECISION-ENGINE-R802`). A connector reads each page through the SDK contract (`SCION-SOURCE-INGEST-R005.40`). The engine ingests and enriches each page (`MEDULLA-UNIFIED-DATA-PLANE-R651.7`).

#### Web-source conformance admission (R067.10)

The existing `FleetCaller` obtains an effect decision from `fleet_gateway`.
The gateway resolves the admitted item again at call time. That decision path
must require the EG evidence record. Its owner is
[MEDULLA-TYPED-PACKS-R807](https://github.com/Knuckles-Team/medulla/blob/main/specs/typed-packs-and-catalog/requirements.md).
No Arbora certification store or operator pass flag grants admission.

The resolved record binds tenant, connector, package revision and pack digest.
It also binds the input/output fingerprints of `web_fetch` and `web_extract`,
the SDK kit revision, complete obligation results, evidence digest and issuer.
It carries issue time, expiry, revocation state and an EG record reference.
Arbora checks it against the active connector and the current fleet decision.
It rechecks the binding at dispatch, including the existing registry digest.
The live catalog currently exposes only an input schema fingerprint. Its
admitted tool value does not carry that fingerprint or a package revision.
Those verified identity and schema producers remain missing prerequisites.

The authorized evidence issuer and deployed-revision producer are unresolved.
The SDK's local fixture report is not an authority. Until EG and the host
bind those producers, `research.web` cannot claim this admission guarantee.
Missing, stale, revoked, wrong-tenant or mismatched evidence refuses before any
child call. A policy refusal never triggers fallback to another connector.

Call path: served route -> `invoke` (`arbora/api/invoke/pipeline.py:863`) -> `research.web` handler (`arbora/api/ops/research.py`) -> engine query -> engine `Decide` -> engine work item of kind `WebPage` -> SDK ingest worker -> connector `web_extract` -> engine `SourceIngest`.

Backends: `webarchiver` (`CONN-WEBARCHIVER-WEB-SOURCE`) is primary. `archivebox` (`CONN-ARCHIVEBOX-API-WEB-SOURCE`) is secondary and the fallback for `upstream_failed` or an unreachable primary. A policy refusal never falls back. Both backends produce the same Document; only the recorded backend differs.

Reuse: the ingest runner port of `ARBORA-OPS-R020.1`, the job status read of `ARBORA-OPS-R020.3.1.2` and the open-web screen of `ARBORA-OPS-R042`. The `web-crawler` skill of universal-skills calls this operation (`US-WEB-RESEARCH-R001`).

Budget: 5 pages and a 60 s deadline by default, with at most 32 pages and 300 s. These are starting defaults. A measurement on this platform replaces them.

### Connector sources through the SDK sync runner (ARBORA-OPS-R020.6)

Depends-on: [SDK source sync runner](https://github.com/Knuckles-Team/agent-connector-sdk/blob/main/specs/SCION-SOURCE-INGEST/spec.md)

Arbora serves connector sources. It owns admission, scopes and the durable job. The SDK owns the declarations and the runner. The engine owns `SourceIngest`, KV and WorkItems. No engine change is needed.

Call path for `ingest.sources.sync`: `invoke` → `sync_source` (`arbora/ingest/service.py`) → `ConnectorIngestRunner.sync_source` (`arbora/ingest/connector_sources.py`). The runner submits and claims one WorkItem of kind `arbora.ingest.source_sync` through `arbora/work_items.py`. It then runs `SourceSyncRunner.sync` with a session over `LateFleetGateway.call`. Each tool call passes fleet admission with the read effect. The runner commits the WorkItem outcome after the run.

`ingest.sources.list` reads the configured fleet servers. For each server it calls the read-only `<prefix>_ingest_sources` tool. A server without the tool contributes no source. `ingest.sources.status` reads the shared KV checkpoint `ingest-source/<connector>/<source>`.

A sync is resumable. The KV checkpoint keeps the cursor and the record digests after each accepted batch. A later sync with a new idempotency key resumes from that checkpoint.

#### 2026-10-18 installed-wheel model fixture correction (ARBORA-OPS-R001)

The unary A2A boot check copies its local model server into the isolated test directory. It waits for that subprocess to listen before starting Arbora. A missing or exited fixture must report its startup log rather than surface as a later model connection error. Qualification covers actual loopback completions and the workflow fixture bundle. TUI qualification requires a published client with the current A2A contract. The published ACP client is not compatible evidence. This correction grants no host authority and makes no streaming or production-model claim.

#### 2026-10-18 published TUI qualification dependency (ARBORA-OPS-R001)

The test extra must install the published A2A-capable TUI client. The wheel boot job exports this extra with hashes. It runs the existing headless prompt test against the authenticated local stack and model fixture. Passing requires the expected model reply and no skipped tests. Source checkouts do not replace this package qualification.

The published client must include its Textual stylesheets. Mounted-terminal acceptance consumes the same locked wheel as headless acceptance; neither may rely on assets from a source checkout.


The native reader is stateless and receives ExecutionContext for each call. It reuses caller-bound EG dispatch authority checks and binds exact caller claims. The serving root composes it without retaining request identity. Publication still needs real native run admission and a live lease from A2A; no producer or harness decision is invented. EG 2.27.5 installed acceptance remains pending.


The remaining producer uses MEDULLA-DURABLE-KERNEL-R028.4 for native run-owner admission
and R028.5 for the exact live fence and snapshot transaction. A2A currently
passes its verified session and exact native claim through a private, revocable
host scope while AU executes. The scope binds canonical task, context and run
identities without adding authority to model input, client metadata or events.
Trusted TaskPlanConfig opts A2A admission into native run ownership. EG assigns
the WorkItem ID, returned directly as Task.id. Get/list/cancel use that ID.
The authoritative metadata preserves the original run correlation. No alias
store or copied engine identity algorithm is used. Legacy admission remains the
default. Durable TaskPlan publication and planner/dispatch integration remain
missing; native admission alone does not enable dependency execution.
MEDULLA-DECISION-ENGINE-R128.3 and R128.6 define the harness answer and scaffold rule.
Successful served evaluation remains an owner implementation prerequisite; a
test-supplied decision cannot stand in for it. No additional user policy decision
is identified for this reader slice.

### Served harness component and improvement library operations (R068)

arbora serves the reads and the adoption of the versioned harness
substrate. The component reads bind to the engine query of
MEDULLA-ORCH-VOCAB-R801 under `kg:read`. The lesson query binds to
MEDULLA-ORCH-VOCAB-R802.3. The report reads the contrast and the decision
record of MEDULLA-DECISION-ENGINE-R803. The adoption commits only a
decision record that names the engine decision. It routes through the
service executor only, per the ARBORA-OPS-R021.1 pattern. It writes
the adopted harness of MEDULLA-ORCH-VOCAB-R802. arbora computes no
ranking and stores no harness content. The engine is the sole
authority for versions, contrasts and lessons. The in-run cycle that
drives these operations belongs to meristem (MERISTEM-HARNESS-CYCLE-R001).

### Served source operations (R848)

arbora serves the source operations over the engine source control.
`source.tree`, `source.blob`, `source.diff`, `source.history` and
`source.blame` are reads. `source.commit` submits a changeset.
`source.land` applies the landing policy of R849. `source.revert`
reverts a landed changeset. Each operation is one typed tool. The
tools carry read-only and destructive hints. Admission is per
principal and per path ACL.

The development surface is served through the repository-manager
connector's tools. repository-manager is the development surface used
inside arbora MCP. arbora serves the underlying `source.*` operations.

#### 2026-10-20: R848 decomposition; read delivery on the pinned EG 2.27.3 substrate (R848.1, R850)

R848 splits into `ARBORA-OPS-R848.1` (the source reads -- delivered),
`ARBORA-OPS-R848.2` (the source writes -- pending the engine changeset
substrate) and `ARBORA-OPS-R848.3` (the `source.diff` read --
specified). `ARBORA-OPS-R849` and `ARBORA-OPS-R851` are unchanged.

Op-to-tool mapping: arbora serves the `source.*` operations in its
operation registry. The development surface inside arbora MCP exposes
them through the **repository-manager connector's tools**. Those
tools map onto the served operations. This lane does not build the
connector. It delivers only the served operations and the typed port
they bind.

One typed read op per engine read. Each binds to the stateless
`SourceReader` port. `NativeSourceReader` implements the port.
Composition happens at the serving root. Each call runs under the
admitted caller's own engine claims, on the verified session graph. An
uncomposed reader fails closed with a typed `UNAVAILABLE`.

| Served operation | Engine reads (pinned 2.27.3 contract) | Scopes |
|---|---|---|
| `source.tree` | `GetNodesByLabel` (Branch), `GetSuccessors`, `GetNodePropertiesBatch`, `GetEdgePropertiesBatch` | `node:read`, `edge:read` |
| `source.blob` | the tree reads plus `BlobFetchBegin`/`BlobChunkGet`/`BlobFetchEnd` | `node:read`, `edge:read`, `blob:read` |
| `source.history` | the tree reads over every live ref of the repository | `node:read`, `edge:read` |
| `source.blame` | the tree reads (membership-edge last touch) | `node:read`, `edge:read` |

Substrate honesty, reported in the outcomes, never hidden. The
projection stores no directory nodes. Directories derive from the
`FileVersion` path prefixes. `source.blame` serves the per-file
last-touch revision. Its `line_level` is always `false`.
`source.history` lists the per-ref last touch, without a commit DAG.
`GetEdgePropertiesBatch` answers one property-blob list per
`(source, target)` pair. The reader takes the stored `hasFileVersion`
membership edge per pair. A branch label scan that never sees a short
page (256 x 256) refuses `UNAVAILABLE`. The answer is unknown, not
empty.

`source.blob` exposes the manifest reference in `content_digest`, as in the
existing source projection. It also returns `content_sha256`, the lowercase
SHA 256 of the bytes returned by the admitted read. This separate value lets
clients detect cached-byte corruption without confusing a manifest key with
the digest of file content. The hash does not grant authority to reuse bytes.
The client must bind cache use to the admitted caller and source revision.
The server writes UTF-8 text to JSON `content` when decoding succeeds. For
other bytes, the server writes base64. `content_encoding` identifies the form.

R850 delivers `GET /api/v1/source/checkout` as an NDJSON stream.
Directories resolve recursively, then files. Every directory listing
admits through the single `invoke` chokepoint as the `source.tree`
operation. The endpoint carries no authority logic of its own.
Directories stream before files. Every entry frame carries its
`dir:`/`file:` cursor. A resume continues from the last acknowledged
cursor. A denied subtree root answers with the JSON error envelope
before any content. A denied subpath ends the stream with a terminal
error frame. Traversal and frame counts stay bounded: 4096 tree
calls, 100000 entries.

### Server-side landing policy (R849)

`source.land` applies the landing policy on the server. Before
landing, the fast gates of the pipelines gate standard run against the
changeset's tree. They are format, hygiene, secrets, types and
tests-fast. A failing fast gate refuses the landing with a typed
reason. After landing, the full suite runs. On failure, the engine
records the bisect and revert decision of MEDULLA-SCM-R009. No merge queue
is kept.

### Virtual checkout endpoint (R850)

The endpoint serves a virtual checkout as a stream. It resolves
directories, then blobs. Resolution is recursive and resumable. A
resumed checkout continues from the last acknowledged entry. Clients
obtain only what they need. The stream honors the caller's path ACL.

### Git bridge (R851)

The bridge serves a git smart-HTTP read endpoint. It accepts clone
and sync requests over EG trees for legacy git tools. Mirror push
goes to the public git hosting mirrors. The repository-manager
connector owns mirror sync and the connector mapping. arbora serves
the underlying `source.*` operations.

### Graph-driven development, context, governance and wire-access operations (R848.4, R852 to R858)

These rows serve engine methods. arbora adds admission, scopes, approvals and tool hints. It
holds no rule, role table or policy for any of them.

| Row | Operations | Engine owner |
|---|---|---|
| R848.4 | `source.edit_symbol` | MEDULLA-SCM-R013 |
| R852 | `harness.optimize`, `harness.promote`, `harness.rollback` | MEDULLA-DECISION-ENGINE-R804, R805 |
| R853 | `defect.*`, `release.record`, `deployment.record`, `spec.status`, `lifecycle.trace` | MEDULLA-SDLC-R001 to R006 |
| R854 | `retrieval.feedback`, `agent.knowledge_scope.set` | MEDULLA-FEDERATED-QUERY-R704, R705 |
| R855 | `product.*`, `access_request.*` (catalog reads are intent-routed graph queries) | MEDULLA-TYPED-PACKS-R801, R802, R805; MEDULLA-UNIFIED-DATA-PLANE-R764 |
| R856 | `quality.*`, `profile.run`, `lineage.columns` | MEDULLA-UNIFIED-DATA-PLANE-R761 to R763 |
| R857 | SPARQL 1.1 Protocol and Graph Store HTTP Protocol routes | MEDULLA-FEDERATED-QUERY-R707 |
| R858 | `wire_access.grant`, `wire_access.revoke` | MEDULLA-ENGINE-PARITY-R007 |

Each new module registers in the curated module loop at `arbora/api/ops/registry_factory.py:52`.
Each handler calls its generated `eg.*` method. The registry then lists the tool with its
read-only or destructive hint.

### Served program optimization operations (R860)

The engine compiles programs and holds the champion pointer (MEDULLA-DECISION-ENGINE-R810, MEDULLA-DECISION-ENGINE-R812). arbora serves three thin operations over them. `program.optimize` submits the job. `program.promote` and `program.rollback` need an approved plan and commit through the engine. arbora holds no score, threshold or verdict.
#### 2026-10-22: durable public replay (ARBORA-OPS-R021.4.7)

Reuse canonical WorkItem ownership and EG RunEvent nodes, not a host event store.
AU owns event sequence and completion. The public v1 projection carries
`schema_version: arbora-run-events-v1`, `event_id`, `sequence`, `run_id`,
`task_id`, `type`, `category`, `terminal` and a closed `payload` projection.
An exclusive `after` integer resumes immutable events; pages are bounded to
1,000 events and 1 MiB. Missing sequence or a gap returns unavailable rather
than silently reconstructing history. A historical terminal reply remains
available through A2A even when ordered replay is unavailable.

The TaskPlan proposal is an explicit typed DAG, not semantic decomposition of
arbitrary prose. EG owns validation/provenance, Arbora admission and AU execution.
The existing single-step default does not count as graph decomposition.

Replay stabilization preserves each event’s child task identity. It refuses repeated event IDs and events after a terminal cursor. It retains terminal state on an empty subsequent page. Canonical WorkItem lifecycle states project to client
run states; permission failures are never converted to unavailable history.

A metadata-only census checks at most 10,001 rows before payload pagination.
Histories above 10,000 events or with earlier gaps, repeated IDs or terminal
continuation fail closed. Owner and query engine refusals retain their native
code through the shared HTTP/MCP pipeline.

#### 2026-10-22: native replay task identity (ARBORA-OPS-R021.4.7)

Both run reads accept the authoritative root `task_id` separately from `run_id`.
Authorize that task through the shared WorkItem authority, then match the stored
`a2a_run_id`. Metadata without that field requires equal task and run IDs.
Never derive native IDs or scan owners. Event task IDs still identify children.
Payload hydration uses small bounded batches and stops at the raw page budget. This is a memory bound, not a performance qualification.


#### 2026-10-22: native owner boundary decomposition (ARBORA-OPS-R001)

Factor native claim validation, scoped execution, admitted identity validation,
and WorkItem submission into bounded helpers. Preserve authority and ledger routing. Preserve exact owner graph, separate WorkItem/run identities,
revocation, lease fences, usage, and fail-closed unsupported-owner behavior.
Run-event ordering and terminal record validation retain existing semantics.
The committed terminal reader still routes via session.graph; a separate
owner-routing slice must bind the trusted WorkItem engine graph and test
session/owner graph divergence before changing this behavior.
#### 2026-10-22: Decompose public replay validation

ARBORA-OPS-R021.4.7 keeps its admission and replay contract unchanged while
separating event identity, safe payload projection, ordered page validation,
metadata census, bounded hydration and census reconciliation into focused
helpers. Owner admission remains before metadata queries or payload reads.
Existing replay, retention, payload and root-task binding tests remain the
behavioral acceptance evidence; scoped complexity checks cover every helper.

Validation: 77 replay, retained-history, event-payload and native-owner cases
pass. The 28 run-operation cases pass with the shared API fixture explicitly
loaded. Scoped Ruff and mypy pass. CCC 1.6.0 reports all 18 functions in the two
changed modules within cyclomatic 10 and cognitive 15; no limits or exclusions
changed. This is consumer-side regression evidence, not native producer or
released-dependency qualification.

#### 2026-10-22: immutable native admission recovery (ARBORA-OPS-R001)

Before native submission, read the configured EG owner-bound run admission.
Compare every original Submit field and context field except issuance and expiry
timestamps. Matching admissions reuse only the engine-issued identity, never
resubmit historical context. Recover ambiguous submits with one owner lookup;
refuse mismatches and unavailable legacy evidence. Lease authority is unchanged.

#### 2026-10-22: compose failure recovery through the public runtime facade

ARBORA-OPS-R001 composes immutable admission recovery, authorized completed
retry reads, planner failure accounting, failed A2A receipts and native owner
graph terminal reads. New runtime imports use meristem's allowed runtime
facade and preserve the owning classes. Dispatch returns completed retries
before execution, so its remaining execution path needs no duplicate terminal
branch. Source-overlay checks do not qualify released dependencies or native
terminal production.

### Served dashboard operations (R861)

No spec owned user-saved assets. The search `git grep -n -i "dashboard\|catalog asset\|saved query" -- specs` found only the gateway layout router (R039) and the fleet catalog operations. Neither stores a user document. R861 extends this spec because it owns served operations. The consumer is OVERSTORY-DASH-R010 in agent-webui.

The engine stores each dashboard as a catalog asset with an owner, grants and a revision. arbora serves the operations and holds no store. The engine catalog asset rows do not exist yet. An medulla row must define the asset type, the owner and grant facts, and compare-and-set on the revision. R861.8 depends on that row. Until it lands, the operations stay SPECIFIED.

Call path: the served `invoke` receives the call and resolves the caller principal and tenant. It validates params. It then calls the engine through the client in `arbora/api/ops/dashboard.py`. `dashboard.delete` follows the existing `Confirm.PLAN` pattern of R860.3. `dashboard.list` and `dashboard.get` are reads. `dashboard.save` and `dashboard.share` are writes. Panel queries remain opaque strings. A later `query` call, made by the viewer under the viewer principal, runs them.

#### 2026-10-24: shared execution explorer, without a parallel graph service

`ARBORA-OPS-R021.4.8` and `ARBORA-OPS-R021.4.9` extend the existing
`runs.get` / `runs.events`, RunTraceReader and public projection. They do not
introduce another store, event bus or authority. AU supplies execution facts;
Arbora admits and projects them; the native owner remains authoritative.
Both terminal implementations, agent-webui and geniusbot consume this contract.

Preserve public replay v1 semantics and its existing consumers. Version or
capability-negotiate new graph, lineage and transcript projections; unsupported
versions return an explicit refusal. Never reinterpret an old event's `task_id`
or relax existing decoder invariants to admit a new projection.

Identity fields have different meanings: request `task_id` is the root WorkItem
or A2A task; `run_id` is execution identity; event `task_id` is a run-local step;
`context_id`, when owner-issued, is conversation identity. A graph node has a
stable structured key `(run_id, node_kind, local_id)`, plus its separately
validated root owner binding. A real nested run carries its own run identity
and an explicit spawning-node reference. An AU plan step without a conversation
is still a useful selectable node, but it is not a message destination.

The snapshot includes its root binding, version, nodes, typed edges, event
cursor and completeness/continuation metadata. At a recorded cursor it describes
only known state, including pending declared plan steps. Each edge has stable
endpoints and a kind: `spawned_child` means containment; `depends_on` means a
scheduling prerequisite, including fan-in. Never synthesize either from display
names, depth, temporal order or trace parentage. The dependency subgraph remains
a DAG; malformed or inaccessible topology is reported, not repaired by a client.

Updates reuse persisted RunEvent IDs and per-run sequence. Multi-run views carry
one cursor per authorized run, not a fabricated global order. Discovery of a new
nested run requires its explicit owner binding and its own snapshot/cursor.
Reconnect resumes exclusively after the cursor; an exact duplicate is harmless,
a conflicting duplicate or gap requires unavailable state and a fresh read.
Snapshot/update reconciliation must use a consistent covered cursor. Page/node,
edge, depth and byte bounds are explicit; truncation never appears complete.

Node detail reads reuse the same owner-first access path. Public summaries are
explicit producer-authored summaries, not hidden chain of thought. Raw tool
arguments/results are not automatically public. A record carries source event,
record kind and visibility. Fields outside the existing public projection
remain omitted or redacted. Transcript availability requires actual authorized
user/assistant history, not a reconstruction from traces. Capabilities are
computed from the current authorized lifecycle and installed producer contracts.

First slice: read-only flat dependency-plan snapshot and lifecycle updates using
already supported owner-bound reads, with every write capability false. Next:
producer-declared nested lineage and permitted detail records. Last: the separate
active-message and completed-continuation admission contracts in
`ARBORA-RELEASE-R003.4.12` / `.13`. Installed producer and served acceptance are
required before any client advertises an interaction. No EG changes or new native
authority work are part of this specification change.

#### 2026-10-24: bounded flat read extension

R021.4.8.1 is the first bounded slice, not a replacement for R021.4.8.
`runs.execution_graph` negotiates a new projection with a required schema version
and operation discovery. Existing `runs.get` and `runs.events` are unchanged.
The shared NativeRunReader first resolves the canonical root WorkItem/run pair.
It reads the native current-plan snapshot under the same verified caller, then
uses the existing ordered event census and bounded hydration. It checks the
native plan again before returning, refusing a changed binding or expiry.

The projection contains the full declared flat topology, never prompts or
outputs. It keeps at most 1,000 events within the existing one-MiB page bound;
the full metadata census retains its 10,000-event cap. Lifecycle evidence names
the original event ID and sequence and must match the run and plan digest.
Missing task events mean unobserved state, not pending or completed. Lifecycle
coverage remains explicitly incomplete even when there are no further observed
events or the root is terminal. A terminal root never completes its steps.
Expired or absent current-plan publication cannot support historical topology.
Unsequenced tool-call records remain unsupported, never silently filtered.

This slice has no spawned children, transcript, message target or continuation.
Nested production and snapshot/update reconciliation remain required by the
parent row. Native-service acceptance is not claimed by source fixtures.

The ARBORA_TASK_PLAN operator object carries no scaffold option. Under the harness
release the scaffold is owned by the run loop, so the operator object cannot enable or
disable it, and an operator object that still names `plan_scaffold` is refused at
startup. Arbora does not infer a HarnessConfig decision or accept authority from request metadata.

R021.4.8.2 retains the parent row's nested production and snapshot/update proof.
It remains open after the flat slice passes its source checks. The parent row
cannot close from the flat slice alone.

#### 2026-10-24: boolean schemas in the compatibility gate

R026.2 compares legitimate JSON Schema booleans before dictionary traversal.
An input schema must not narrow the previously accepted values. A result schema
must not widen the values that existing callers must handle. In comparisons
with a boolean, an empty object schema means true. Existing dictionary-to-dictionary
checks and provider-digest review requirements remain unchanged. Invalid schema
types fail closed. Tests include the installed provider's unconstrained result.

The flat projection permits canonical keys for the full run/step ID bounds,
including non-BMP Unicode. It counts serialized node and edge contributions
before whole-snapshot serialization, then checks the exact final byte size.

#### 2026-10-24: bounded graph validation functions

R021.4.8.1 separates predecessor validation and lifecycle transition validation.
The extraction preserves validation order, identity checks, bounds and refusal
messages. Source tests cover every step-state and task-event pair. This does not
expand the projection or qualify the parent requirement.

### Medulla companion rows (2026-10-28)

- `ARBORA-OPS-R069`: Plan the Arbora-owned part and its link to the Medulla row in requirements.md.
- `ARBORA-OPS-R070`: Plan the Arbora-owned part and its link to the Medulla row in requirements.md.
- `ARBORA-OPS-R071`: Plan the Arbora-owned part and its link to the Medulla row in requirements.md.
- `ARBORA-OPS-R072`: Plan the Arbora-owned part and its link to the Medulla row in requirements.md.
- `ARBORA-OPS-R073`: Plan the Arbora-owned part and its link to the Medulla row in requirements.md.

### Build contract

This section applies to `ARBORA-OPS-R009.6` to `ARBORA-OPS-R009.9`, `ARBORA-OPS-R024.6` and `ARBORA-OPS-R897` with its children. Each row must pass the pre-commit gates on the first commit.

#### Gates and values

The values come from `.pre-commit-config.yaml` and `pyproject.toml`.

- Ruff selects `E`, `F`, `I`, `UP` and `B` with line length 88 and Python 3.12. Imports must stay sorted. Ruff format runs on every staged file.
- Mypy checks every new module. Params and result models are typed `pydantic` classes. A handler returns `dict[str, Any]` as the existing handlers do.
- Vulture runs at confidence 95 and finds any new function with no caller. Each helper must have a production caller.
- The wiring gate `scripts/check_wiring.py orphans` fails a module with no production fan-in and no fan-out. `hooks.py`, `participants.py`, `assistants.py`, `_engine.py`, `memory_subscriptions.py`, `webhook_delivery.py` and `memory_webhooks.py` each get their fan-in from the registration line named in their row.
- The shared complexity gate caps new functions at cyclomatic 10 and cognitive 15, with at most 35 statements. Split a longer handler into named helpers.
- The clone gate allows 0 new clone pairs among changed functions. The two modules `participants.py` and `assistants.py` share one builder table and one result mapper.
- The surface gate `scripts/check_api_surface.py` expects the added operations in the registry. The scope gate expects the five new scopes in `arbora/security/scope_registry.py`.

#### Shapes

- Dispatch on an operation is a table from operation id to engine method and op name. No handler branches on the operation id.
- A request is one pydantic model or one dataclass. `HookRequest` and `DeliveryRequest` replace argument lists.
- A function takes at most one boolean parameter. Use an enum such as `HookPoint` otherwise.
- Each new concern has its own file under 900 lines. Hooks live in `arbora/api/invoke/hooks.py`. Participant operations live in `arbora/api/ops/participants.py`. Assistant operations live in `arbora/api/ops/assistants.py`. The engine send helper lives in `arbora/api/ops/engine_calls.py`.
- Reuse these helpers and write no near-copy: `build_read_op`, `build_write_op`, `Params`, the span masker of `arbora/security/log_redaction.py`, `Registry.get`, `_typed_refusal` and the KV calls of `arbora/api/ops/memory.py`.
- Register every module where the wiring gate sees it: `registry_factory.py` for operation modules and `InvokeServices` for the hook chain.

#### Design points

- The engine owns every memory fact and refusal. Arbora forwards the caller's own session and adds no rule.
- The input hook runs after `_resolve` and before `_confirmation_gate`. The call then has a verified caller, and no audit or effect reservation exists yet.
- The output hook runs before `_record`, so the effect journal stores the hooked outcome and a replay returns it.

### Autonomous delivery

Rows `ARBORA-OPS-R896.7` to `ARBORA-OPS-R896.13` serve the delivery of open rows as pull requests. The engine holds every delivery record and every decision. Arbora admits, carries and executes. It verifies code-host webhook signatures and stamps a principal on a person's event. It starts each assignment on a reserved development lane and keeps one slot for a person's input. It writes to the code host only through governed effects with receipts. It calls an arm tool only after an `arm` verdict and an owner receipt bound to the head commit. The registry denies every merge tool to the platform principal.

### Memory, contradiction and onboarding operations (R897.9, R897.10, R898.9)

Seams: `contracts/as-of-time-unit.md`, `contracts/contradiction-review.md` and `contracts/first-agent-receipt.md`. The operations are wrappers over existing engine methods and registered operations, so each handler stays short and adds no rule of its own. `query.as_of` builds the engine `AS OF` stage from a caller instant, in milliseconds, and refuses a query that already holds a stage. `fact.supersede` and `fact.invalidate` preview the interval to close and the live edges left alone, then execute through the plan flow. `contradiction.resolve` carries one reviewer decision to the engine, which closes the interval in one batch. `onboard.first_agent` runs four registered operations in a closed list and writes one receipt record. Rejected design: one handler per memory question, because the intent tools already route every engine method. Failure modes are in the matrix of `test-spec.md`.

### Process models as governed agent DAGs (R898)

Arbora serves four operations in the new module `arbora/api/ops/processes.py`. `process.plan` reads the engine decision `Decide` `ProcessPlan` and returns it unchanged. `process.run` maps the plan to a meristem `RunPlan`, admits it and starts it through `execute_task_plan`. Agent steps take their prompt text from the bound prompt; arbora builds the agent from it and chooses nothing. Tool steps keep their governed calls. Branch, decision and approval steps pass to the run loop, which asks the bound decision port for each verdict. `ApprovalBroker` implements the approval waiter port; `process.approval.decide` is a human, plan-confirmed, idempotent operation with the step's approver role. The BPMN, DMN and ArchiMate exchange and sync methods of the engine are generated `eg.*` operations.

```mermaid
sequenceDiagram
  participant C as Caller
  participant A as Arbora
  participant E as Medulla
  participant M as Meristem
  C->>A: process.run
  A->>E: Decide ProcessPlan
  E-->>A: sealed plan and bindings
  A->>M: iterate_run with bound ports
  M->>A: approval wait
  C->>A: process.approval.decide
  A-->>M: approved
  M->>E: Decide BranchSelect (through the decision port)
  E-->>M: taken arms
```

### Multimodal prompts through one modality seam (R899)

The package `arbora/modality/` holds the seam. Entry points build `MediaPart`s and call `ModalityNormalizer.normalize`. Handlers are registered per modality. The audio handler finds the fleet's `speech-to-text` tool by its input contract and calls it through the in-process `find` and `act` verbs, so the call takes the governed `fleet.call` path. Provenance records link each transcript to its audio by digest. Image and document handlers plug into the same registry later; until then such parts are kept and named in the prompt text.

```mermaid
sequenceDiagram
  participant U as Chat, A2A, MCP or HTTP caller
  participant A as Arbora entry point
  participant N as ModalityNormalizer
  participant F as fleet.call
  participant T as speech-to-text tool
  participant H as Harness
  U->>A: prompt with an audio part
  A->>N: normalize(text, parts)
  N->>F: find speech-to-text, then call
  F->>T: transcribe_speech(artifact_b64, digest, media_type)
  T-->>N: speech-transcript/1
  N-->>A: text, attachment, transcript link
  A->>H: run on the text
```

### Operations the web interface still needs (ARBORA-OPS-R904 to R914)

Pre-untangled design for these rows, one line per answer.

- Owner. Arbora owns the door: each operation, its scope and its refusals. Medulla owns the facts and the query constructs (the aggregate, order and edge-source query rows). Overstory owns only the screen and the UQL text of each view.
- Cohesion. Operations that change together share a module: documents, settings and models, ontology objects, chats, workspace files, Atlas, agent library and prompts, fleet administration, ecosystem widgets.
- Dependency direction. Handlers call ports declared in `arbora/api/ops/ports.py` (`ARBORA-HOST-R038.1`); they import no subsystem.
- Interface depth. Each operation is one id with a closed request and result shape. A handler under 60 lines delegates to an engine binding, UQL or a connector call.
- Special cases. None. A route family takes a mapped operation or a new one. No route keeps a host-local answer except the allowed browser-local set (`info`, `agent-icon`, `download`, `sessions`, `mcp tools and apps`).
- State. Connection, mapping, change, goal and workflow states belong to the machines of their owners. No handler holds a status flag.
- Environment. The workspace root and the specification repository are settings of the features that read them.

Order. R904 and R907 first (the memory and link routes need only the existing masking row, extended by the node-write child R844.2), then R906, R909, R910, then R908, R911, R912, R913 and R914. Each row is one to four PRs of one handler module each.

### Inventory build and description (ARBORA-OPS-R959)

Pre-untangled design for the rollup `ARBORA-OPS-R959`.

1. **Owner.** Arbora owns the two served operations and the collection through `fleet.call`. Medulla owns the vocabulary, identity, lifecycle and hosts-file functions. Each connector owns one probe tool.
2. **Cohesion.** Collection, record building and ingest change together and live in `arbora/inventory/`. The two operation specs live in `arbora/api/ops/inventory.py` with the other composite operations.
3. **Dependency direction.** `arbora/api/ops/inventory.py` imports `arbora/inventory/`. `arbora/inventory/` imports `medulla.engine` and the SDK. Nothing in `arbora/inventory/` imports an operation module.
4. **Interface depth.** The public surface is `build_records`, `collect_bundle`, `verify_bundle`, `InventoryIngestWriter` and `render_machine_markdown`. The new shared abstraction is `FleetCaller` in `arbora/api/ops/_common.py`. Its two call sites are `arbora/api/ops/research.py` and `arbora/api/ops/inventory.py`.
5. **Special cases.** An unreachable host and a missing probe use one typed refusal path each. A replay uses the same `build_records` as a live run.
6. **State.** Arbora holds no state. The lifecycle state is read from the bundle and set only by `lifecycle_step`, which calls the engine machine.
7. **Environment.** None. The hosts file is a request parameter. Connector names are constants of `probes.py`.

Data flow of `inventory.build`:

```text
hosts_yaml --> normalize_hosts_file --> collect_bundle (fleet.call x3 kinds) --> InventoryBundle
InventoryBundle (or replay) --> verify_bundle --> build_records --> InventoryRecordSet
InventoryRecordSet --> InventoryIngestWriter --> KnowledgeIngest.submit --> SourceIngest (tenant graph)
```

Determinism rules: the hosts file normalizes to sorted data. The bundle sorts its probes. The record set sorts entities and relationships. Lists sort and drop duplicates. A timestamp enters only through `collected_at` and appears only in `observedAt`. Canonical JSON has sorted keys and integers only. Two builds from one hosts file and one bundle produce one `records_digest`.

Failure modes: a refusal happens before any write. The ingest is one reconcile batch, so a failed batch changes nothing.

Format of the description (golden file `tests/fixtures/inventory/golden/describe-alpha.md`, new):

```markdown
# alpha

| Field | Value |
|---|---|
| Machine | `urn:machine:uuid:d1c2987bf12e8996acbc7828e5d417f9` |
| Lifecycle | active |
| Identity | uuid: `123e4567-e89b-12d3-a456-426614174000` |
| Roles | compute |
| Groups | rack-a |
| Addresses | 192.0.2.10 |
| Management address | 192.0.2.110 |
| Operating system | Example OS 1.0 (kernel 6.0.0) |
| Architecture | x86_64 |
| Memory | 64.0 GiB |

### Workspace served operations and channels (ARBORA-OPS-R946)

Pre-untangled design for the rollup `ARBORA-OPS-R946`.

- Owner. Arbora owns the door: names, scopes, admission, relay and refusals. The workspace host owns files, processes and trust. The engine owns changesets.
- Cohesion. One module `arbora/api/ops/workspace.py` holds every `workspace.*` entry. One route module holds the channel endpoint and one holds the preview proxy.
- Dependency direction. Handlers call the fleet call path and the engine ports. They import no host code and no process code.
- Interface depth. Each operation is one id with a closed request and result. A handler under 60 lines validates, resolves the workspace in the caller's tenant and delegates.
- Special cases. None. Anonymous mode and a foreign workspace use the existing admission and the existing elevation operations.
- State. Arbora stores one context snapshot per principal (60 s). The host holds the workspace lifecycle and trust machines.
- Environment. The preview origin and the channel caps are settings of the rows that read them.
- The editor-context route family is served by `workspace.context.set` and `workspace.context.get` (`ARBORA-OPS-R946.5`). It is no longer a browser-local answer.

## Processors

| Socket | Model | Cores | Threads |
|---|---|---|---|
| 0 | Example CPU | 8 | 16 |

## Memory modules

None recorded.
```

The golden file continues with the remaining sections in the order of `ARBORA-OPS-R959.9`.

## Phase 2: Task approach

The row `ARBORA-OPS-R987` belongs to the release train after the current medulla release.
The rows `ARBORA-OPS-R988`, `R988.1`, `R988.2`, `R988.3`, `R988.4` and `R988.6` are part of the current release train: the current medulla release depends on them (`MEDULLA-INGEST-WORKER`, `MEDULLA-CQ-DOC`).

tasks.md carries one numbered task line for each active row. Tasks run producer first. A task marked `[P]` may run in parallel with its neighbours. The development rows `R896.1` to `R896.5` run after the engine rows they cite.

## Complexity Tracking

none

## Build contract

Each row names its test. The repository pre-commit and pre-push hooks and the pull request gates apply. No row may use a suppression or a ratchet. The development operations must add no per-question operation and no policy table.

## Production caller chain

Each row names its entry point and caller chain in its own text. The development rows enter at the MCP intent tools, pass `invoke`, and reach `arbora/api/ops/development.py`. That module calls the engine and holds no decision.

The delivery rows add two entry points. Code-host webhooks enter at `POST /api/v1/development/scm-events/{connector}` and reach `arbora/development/scm_intake.py::handle_scm_event`. Pending assignments reach `arbora/development/assignments.py::start_assignment`. Both call the engine and hold no decision. Arming calls a connector tool only after the engine verdict and an owner receipt on the head commit.

### Comparison re-runs, the weekly report and release sign-off (R022.2.14, R022.2.15, R853.8)

Both schedule targets are loop bodies of the one worker, so they share its lease, admission and retry. The engine decides what changed, what evolved and what is missing. Arbora starts the run, delivers the message and carries the approval. The release questions join the question list of `spec.query`, and no new read operation exists.

## Cross-repo seams

- `MEDULLA-SDLC-R014.6` and `MEDULLA-SDLC-R014.7` provide the competency queries that `ARBORA-OPS-R896.1` runs. The medulla contract is `specs/development-lifecycle/contracts/spec-artifact-graph.md`.
- `MEDULLA-SDLC-R012.8` provides the project mode that `ARBORA-OPS-R896.2` serves.
- `MEDULLA-SDLC-R015` provides the dispatch decision that `ARBORA-OPS-R896.3` and `.4` start and observe. `MERISTEM-SCM` holds the task-run row.
- `MEDULLA-SDLC-R017` provides the proposals that `ARBORA-OPS-R896.5` lists and reviews. The medulla contract is `specs/development-lifecycle/contracts/proposal-review.md`.
- `ARBORA-OPS-R896.7` serves the delivery methods that the medulla lifecycle spec adds beside `MEDULLA-SDLC-R015`. Contract: `contracts/autonomous-delivery.md`.
- `ARBORA-OPS-R896.8` takes change-proposal events that the scion-sdk SCM contract (`SCION-SCM-R001` family) normalizes. Contract: `contracts/scm-event-intake.md`.
- `ARBORA-OPS-R896.10` calls the arm and disarm tools of the code-host connectors. Contract: `contracts/merge-arming.md`.
- `ARBORA-OPS-R896.11` writes through governed write-back (`SCION-GOVERNED-WRITEBACK-R004.11`). Contract: `contracts/governed-delivery-effects.md`.
- `ARBORA-OPS-R896.12` starts the meristem run that applies one delivery assignment beside `MERISTEM-SCM-R011`. Contract: `contracts/delivery-assignment.md`.
- `ARBORA-OPS-R899` calls the audio-transcriber `transcribe_speech` tool of `TRANSCRIBE-R002` through `fleet.call`; any connector serving the same `speech-transcript/1` contract qualifies.
- `ARBORA-OPS-R898` serves the medulla process plan (`Decide` `ProcessPlan`) and binds the branch and table verdicts (`BranchSelect`, `DecisionTableEval`). The meristem run loop applies the control steps. Contract: `contracts/process-plan-run.md`, which names the provider rows.

### 2026-11-20 amendment: one durable city state, rendered by many viewers

`ARBORA-OPS-R915.1` narrows the City presence contract. Arbora remains the
admitted, tenant-scoped door. Medulla owns the durable city-state facts and
their revision. Overstory renders and interpolates them. No browser owns the
simulation clock, invents a shared location, or writes another subject's
avatar. The R915 snapshot interval remains the presentation cadence; it does
not make every animation frame durable. The companion heartbeat admits only a
verified human's virtual avatar update and is unavailable in the anonymous
sandbox. The production caller chain is:

```text
Overstory GET /api/apps/city/state
  -> hosted City gateway
  -> ask fleet.city.presence
  -> Arbora invoke/admission
  -> Medulla city-state read (MEDULLA-WORLD-VIEW-R004)
  -> revisioned tenant snapshot
```

The matching authenticated heartbeat follows `write fleet.city.presence.heartbeat`.
It is subject-bound, revision-fenced, and rate-limited before the Medulla write.

### Explicit state machines (ARBORA-OPS-R900 to R903)

Medulla owns the persisted run and work item vocabulary. Arbora owns only the plan lease, which is an in-process preview and confirm record. `R900` deletes a hand-copied run status tuple. `R902` uses the medulla work item enum and its typed refusal. `R901` makes the plan lease one machine and gives a consumed plan its own refusal code. These behaviour rows depend on the medulla vocabulary row the medulla core state-machine vocabulary row.

Machine contracts. Plan lease (`R901`): states `Issued`, `Consumed`, `Executing`, `Done`, `Failed`, `Expired`; terminals `Done`, `Failed`, `Expired`. The 6-edge table, the refusals `PLAN_CONSUMED`, `PLAN_EXPIRED` and `IllegalPlanTransition` are in the row. Design path: `arbora/api/invoke/plan.py` consume (`:186`) -> `_live_lease_refusal` (`:194`) -> `transition` -> `answer_elicitation` (`arbora/fleet/plan_confirmation.py:101`). Hot-path proof: `test_served_preview_confirm_runs_through_the_machine`. Ontology: `R903` classes in `arbora/ontology/state_machines.ttl` extend the core classes of the medulla core state-machine vocabulary row (pending: medulla branch only). Run status (`R900`) and work item commit (`R902`) are consumers: arbora owns no state set, transition function or ontology class for them. The owners are the meristem run status row (`meristem/graph/state.py::transition`) and the medulla work item row (`WorkItemStatus::apply`, pending: medulla branch only). Design path for `R900`: event handling in `arbora/agent_runs.py:442` -> canonical status type. Design path for `R902`: `commit_result` (`arbora/work_items.py:285`) -> engine commit -> typed `TransitionRefused`. Both rows depend on the pending medulla vocabulary rows; record the vocabulary row ID in this prose once plan-conformance accepts it.

### Knowledge factory operations

The operations `knowledge.flag.*` (R950), `knowledge.curation.*` (R951), `skills.friction.*` (R952), `skills.telemetry.ingest` (R953), the discovery reads (R954), `skills.eval.*` (R955), `skills.ablation.run` and `skills.canary.decide` (R956), `skills.canary.start` (R956.1) and `skills.tier.promote` with the persona reads (R957) are thin wrappers over the engine methods that `MEDULLA-DECISION-ENGINE-R708` to `R715` own. Arbora checks the grant, binds the tenant and the principal, and forwards. It holds no flag state, no ranking, no tier list and no cadence. `CuratorScheduler` (R958) only ticks, asks the engine whether a cycle is due, claims the lease and starts the curator agent.
### Graph store media types, bundle operations and guided Discover (R857.3 to R857.5, R923, R924)

Call paths.

Path of R857.3 to R857.5: starts at `create_api_application` (`arbora/api/http/app.py:59`) → `mount_sparql_protocol` (`arbora/api/http/sparql.py:294`) → `graph_store` (`sparql.py:393`) → `run` → `eg.graph.ApplyMutation` with event type `rdf_graph_write`, or `Method::Sparql` with `graph_media_type`. Arbora parses no RDF. The engine owns the parse (engine row for RDF media types).
Path of R923: `get_registry` (`arbora/api/ops/registry_factory.py:16`) loads `operations()` of new `arbora/api/ops/bundle.py`. The transfer routes stream `BlobBegin`, `BlobChunkPut`, `BlobCommit`, `BlobFetchBegin` and `BlobChunkGet` between the HTTP body and the engine. Arbora keeps no bundle bytes.
Path of R924: `load_eg_bindings` (`arbora/api/registry/eg_binding.py:342`) generates the `Discover` operation from the installed contract. The row adds no handler.

Reuse inventory. R857.3 reuses `negotiate`, `answer` and `_refusal`. R923 reuses the read-op pattern of `arbora/api/ops/retrieval.py` and the effect journal. No new store or policy table exists in Arbora.

Decisions. Arbora forwards RDF bodies as text with their media type, because a parser in the door would be a second owner of the format rules. A bundle moves by reference through blob chunks, because a bundle may reach 4 GiB and a JSON body cannot carry it.
- `ARBORA-OPS-R959.2` consumes the pure functions of `MEDULLA-MACHINE-R007`. Contract: `contracts/inventory-machine-functions.md`.
- `ARBORA-OPS-R959.5` consumes the lifecycle functions of `MEDULLA-MACHINE-R007`. Contract: `contracts/inventory-lifecycle.md`.
- `ARBORA-OPS-R959.7` uses the ingest path of `MEDULLA-MACHINE-R006.4`. Contract: `contracts/inventory-record-ingest.md`.
- `ARBORA-OPS-R959.4` consumes the hardware tool of `CONN-TUNNEL-MANAGER-INVENTORY-R008.2`. Contract: `contracts/inventory-probe-system.md`.
- `ARBORA-OPS-R959.4` consumes the inventory tool of `CONN-FAN-MANAGER-R006.2`. Contract: `contracts/inventory-probe-management.md`.
- `ARBORA-OPS-R959.4` consumes the membership actions of `CONN-CONTAINER-MANAGER-MCP-R025.2`. Contract: `contracts/inventory-probe-membership.md`.
- `ARBORA-OPS-R960.1`, `ARBORA-OPS-R960.2` and `ARBORA-OPS-R960.12` use the observer log of `MEDULLA-IDENTITY-R023.16` and read the engine events of `MEDULLA-FEDERATED-QUERY-R745` and `MEDULLA-DECISION-ENGINE-R902`. Contract: `contracts/observer-events.md`.
- `ARBORA-OPS-R916` and `ARBORA-OPS-R916.1` read the statement of `MEDULLA-ORCH-VOCAB-R818`. Contract: `contracts/tool-call-page.md`.
- `ARBORA-OPS-R959.13` writes the observations of `MEDULLA-MACHINE-R010`. Contract: `contracts/machine-observations.md`.
- `ARBORA-OPS-R915.1` and `ARBORA-OPS-R915.2` read and write the city state of `MEDULLA-WORLD-VIEW-R004`. Contract: `contracts/city-state.md`.
- `ARBORA-OPS-R956.1` starts and ends a skill split through `MEDULLA-DECISION-ENGINE-R712.2` and `MEDULLA-DECISION-ENGINE-R712.3`. Contract: `contracts/skill-canary-start.md`.
- `ARBORA-OPS-R962` records a review receipt through the revision review write of `MEDULLA-DECISION-ENGINE-R805.15`, and decides an ontology proposal through `MEDULLA-INGEST-WORKER-R002.18`. Contract: `contracts/evolution-proposal-decide.md`.
- The engine methods and the SDK codec are served and proved by `ARBORA-OPS-R988.1` to `R988.4` and `R988.6`. Contract: `contracts/document-intelligence-ops.md`.
- `ARBORA-OPS-R989` to `ARBORA-OPS-R989.3` provide the typed task operations that the phone client calls; scion-sdk generates the client types from the published schemas. Contract: `contracts/agent-task-types.md`.
- `ARBORA-OPS-R990` to `ARBORA-OPS-R990.3` provide the activity feed and push registration that the phone client reads. Contract: `contracts/activity-feed-and-push.md`.
- `ARBORA-OPS-R022.2.14`, `ARBORA-OPS-R022.2.15` and `ARBORA-OPS-R853.8` consume `MEDULLA-DECISION-ENGINE-R707.7.2`, `MEDULLA-DECISION-ENGINE-R817.12` and `MEDULLA-SDLC-R018.13`. Contract: `contracts/comparison-evolution-and-release-answers.md`.
- `ARBORA-OPS-R890.7` commits the verdict of `MEDULLA-DECISION-ENGINE-R121.101.3` as the record of `MEDULLA-DECISION-ENGINE-R121.101.5`. Contract: `contracts/completion-verdict-commit.md`.
- `ARBORA-OPS-R020.6.9`, `ARBORA-OPS-R022.2.16`, `ARBORA-OPS-R022.2.17` and `ARBORA-OPS-R022.2.18` run what the schedules of the engine queue. They consume `MEDULLA-DURABLE-KERNEL-R887.1`, `MEDULLA-DURABLE-KERNEL-R914`, `MEDULLA-IDENTITY-R744.1`, `MEDULLA-PLACEMENT-R002.601` and `MEDULLA-PLACEMENT-R751.763`. Contract: `contracts/scheduled-runs.md`.
- Seam: evaluation facts: `MEDULLA-DECISION-ENGINE-R912.1`, `MEDULLA-DECISION-ENGINE-R912.2`, `MEDULLA-DECISION-ENGINE-R912.4`. Contract: [medulla-eval-facts.md](contracts/medulla-eval-facts.md).
- Seam: choice of model and reasoning: `MEDULLA-DECISION-ENGINE-R815.1`, `MEDULLA-DECISION-ENGINE-R039.4`, `MEDULLA-DECISION-ENGINE-R801.10`, `MEDULLA-DECISION-ENGINE-R158.8`, `MEDULLA-DECISION-ENGINE-R158.9`. Contract: [medulla-reasoning-choice.md](contracts/medulla-reasoning-choice.md).
