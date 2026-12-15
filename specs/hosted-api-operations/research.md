# ARBORA-OPS — Research

Governing plan: [plan.md](plan.md). This file holds comparison notes for rows that extend the served surface. The rows themselves name no other project.

## Comparison with two public projects (rows R857.3 to R857.5, R923, R924, and ARBORA-RELEASE-R003.4.14 to R003.4.17)

The first project is a graph and agent platform. The second is an algebra of Linked Data operations. It exposes them as MCP tools and as an executable JSON program.

| Capability of the project | Spec row | State |
|---|---|---|
| MCP server with graph, SPARQL and embedding tools, bearer-token authentication | `ARBORA-OPS-R006` (one operation per wire-callable engine method), `ARBORA-FLEET-R044`, `ARBORA-IDENTITY-R008` | Covered |
| Every operation of the algebra exposed as an MCP tool | `ARBORA-OPS-R006`, `ARBORA-FLEET-R044` | Covered |
| stdio and streamable HTTP transports for the tool server | `SCION-CENTRALIZED-CAPABILITIES-R014` and the HTTP and MCP surfaces of `ARBORA-OPS` | Covered |
| A2A serving, streaming and task history | `ARBORA-A2A-R001`, `R010`, `R011` | Covered |
| REST gateway, OpenAPI document, WebSocket | `ARBORA-OPS` (served operations and OpenAPI), `ARBORA-IDENTITY-R004.4` (WebSocket close codes) | Covered |
| Users, API keys, workspaces, JWT, a no-auth mode | `ARBORA-IDENTITY-R003`, `R005`, `R008`, `R014`, `R017` | Covered |
| Model listing | `ARBORA-OPS-R878` | Covered |
| Token usage and cost reads | `ARBORA-OPS-R024.3` | Covered |
| Prompt and tool configuration as served operations | `ARBORA-OPS-R912`, `R922.4`, `MEDULLA-ORCH-VOCAB-R800` | Covered |
| Tool groups that limit which tools an agent sees | `ARBORA-FLEET-R059` (pins), `find` intent discovery, tool-subset admission in `ARBORA-A2A` | Covered by design: discovery is a ranked read, not a static group |
| Config push to running services | `ARBORA-FLEET-R059`, policy safe reload in `ARBORA-FLEET` | Covered |
| Graph Store protocol in many RDF serializations | `ARBORA-OPS-R857.3` to `R857.5` | New |
| Portable bundles for knowledge and workspaces | `ARBORA-OPS-R923` | New |
| Guided graph traversal with seeds and hop restrictions | `ARBORA-OPS-R924` | New |
| Compile a workflow into one JSON program that runs atomically | `ARBORA-RELEASE-R003.4.1` to `R003.4.13` (`agents.plan_run`) | Covered |
| Iterate a step over a computed list, with one write per target | `ARBORA-RELEASE-R003.4.14` to `R003.4.17` | New |
| Operations as `{"@op": ..., "args": ...}` forms with nested calls | `ARBORA-RELEASE-R003.4.6` (`$ref` bindings between tool steps) | Covered in a different shape: a validated DAG, not nested forms |
| No transactions: effects already done stay done | `ARBORA-RELEASE-R003.4.15` (earlier calls stay done) | Covered |

Decisions and rejected options.

- Rejected: nested operation forms. A nested expression tree hides the call order from the engine that validates the plan. A flat DAG with `$ref` bindings lets the engine check bindings, bounds and cycles before any call.
- Rejected: concurrent iteration. The project leaves the order of iterations open. Arbora runs items in order so the effect journal and replay stay exact.
- Not adopted: a bounded loop with carried state. The engine cannot prove a bound for it before the run.

## Grounding

- Invoke chokepoint: `arbora/api/invoke/pipeline.py:1157` (`invoke`), with `_static_refusal` at `arbora/api/invoke/pipeline.py:1011`, rows `ARBORA-OPS-R009` and `ARBORA-OPS-R007.2`.
- Confirmation gate: `arbora/api/invoke/pipeline.py:556` (`_confirmation_gate`), row `ARBORA-OPS-R007.3`.
- Audit preflight: `arbora/api/invoke/pipeline.py:626` (`_audit_preflight`), row `ARBORA-OPS-R009`.
- Executor preparation: `arbora/api/invoke/executor.py:113` (`prepare_executor`), row `ARBORA-OPS-R017.2`.
- Closed error enum: `arbora/api/errors.py:17` (`ArboraErrorCode`), row `ARBORA-OPS-R010`.
- One envelope: `arbora/api/errors.py:1168` (`to_envelope`) and `arbora/api/errors.py:462` (`_engine_error`), row `ARBORA-OPS-R005`.
- Engine contract load: `arbora/api/registry/eg_binding.py:358` (`load_eg_bindings`), `EgContractError` at `arbora/api/registry/eg_binding.py:50`, row `ARBORA-OPS-R006`.
- Registry: `arbora/api/registry/registry.py:74` (`Registry`) and `arbora/api/ops/registry_factory.py:17` (`get_registry`), row `ARBORA-OPS-R007`.
- Generated engine operations: `arbora/api/registry/eg_binding.py:248`, built from the engine contract, row `ARBORA-OPS-R987`.
- HTTP surface: `arbora/api/http/app.py:96` (`create_api_application`) and `arbora/api/http/routes.py:143` (`make_endpoint`), row `ARBORA-OPS-R013`.
- Intent verbs: `arbora/api/mcp/verbs.py:439` (`dispatch_verb`) and `arbora/api/mcp/verbs.py:611` (`mcp_instructions`), row `ARBORA-OPS-R011`.
- A2A surface: `arbora/a2a/mcp.py:37` (`register_a2a_tools`), `arbora/a2a/application.py:699` (`create_a2a_handlers`) and `arbora/a2a/service.py:94` (`A2AService`), row `ARBORA-OPS-R001`.
- Served composition: `arbora/mcp_server/served_invocation.py:671` (`compose_served_invocation`) and `arbora/mcp_server/served_invocation.py:101` (`_with_ingest_runner`), row `ARBORA-OPS-R020.6.3`.
- Existing code read: `ARBORA-OPS-R986`.
- Engine rows: `MEDULLA-REPO-INGEST-R804.2` and `MEDULLA-FEDERATED-QUERY-R654.8`, bound by `contracts/code-intelligence-reads.md`.
- Task operations: `arbora/api/ops/agents.py:528` (`agents.tasks.get`), `:538` (`agents.tasks.list`) and `:548` (`agents.tasks.cancel`) answer the open `AgentResult`. The record model is `TaskRecord` (`arbora/api/ops/agents.py:84`, row `ARBORA-OPS-R967`). Rows `ARBORA-OPS-R989` to `ARBORA-OPS-R989.3`.
- OpenAPI: `arbora/api/http/app.py:229` serves the live document from the registry (`ARBORA-OPS-R025`).
- Client consumer: the phone app reads these results tolerantly until types are published (`UNDERSTORY-DOOR-R001.2`). Its Activity tab polls two reads to find changes (`UNDERSTORY-SURFACES-R007`).
- Activity: the tenant run-trace stream `fleet.city.activity` lives in `arbora/api/ops/activity.py:153` (`ARBORA-OPS-R916`). `arbora/api/ops/access_service.py:95` reads elevations. The task store is `arbora/a2a/service.py:353`.
- Per-principal record: `arbora/api/ops/preferences.py:25` keeps one engine KV record per principal (`ARBORA-OPS-R024.7`, `ARBORA-OPS-R847`). Rows `ARBORA-OPS-R990.1` and `ARBORA-OPS-R990.2` reuse that pattern.

## Assumptions

- A-1: The registry lists each engine method from the contract with no arbora code. Status: decided D-1. Decision: `ARBORA-OPS-R987` is a test only and adds no operation.
- A-2: The phone app needs the task operations typed, not new task operations. Status: resolved-by-fact ARBORA-OPS-R967. Decision: rows `ARBORA-OPS-R989` to `ARBORA-OPS-R989.2` declare closed results for the existing operations and keep the `value` envelope.
- A-3: Client TypeScript types are generated outside arbora. Status: decided D-2. Decision: arbora publishes closed schemas in its live OpenAPI and commits no type file. The SDK generates the types (`contracts/agent-task-types.md`).
- A-4: The activity feed needs no new store. Status: decided D-3. Decision: `ARBORA-OPS-R990` computes the feed at read time from the task store and the elevation list.
- A-5: Push subscriptions are records of one principal. Status: decided D-4. Decision: one engine KV record per principal, namespace `push_subscriptions`, as `ARBORA-OPS-R024.7` does for preferences. Arbora keeps no copy.
- A-6: Every served operation reaches its handler only through `invoke`. Status: resolved-by-fact `arbora/api/invoke/pipeline.py:1157`. Decision: failure-mode authz cells cite `ARBORA-OPS-R009` for rows without their own authz rule.
- A-7: Refusal codes come from the closed `ArboraErrorCode` set or the engine contract. Status: resolved-by-fact `arbora/api/errors.py:17`. Decision: a row names only codes in that set, in the engine contract, or already in its own text.

## Gap sweep

- crud: ARBORA-OPS-R009
- consumers: ARBORA-OPS-R987
- config: ARBORA-OPS-R020.6.3
- docs: ARBORA-OPS-R025
- observability: ARBORA-OPS-R009
- security-privacy: ARBORA-OPS-R007.1
- performance: ARBORA-OPS-R012
- deploy: ARBORA-OPS-R004
- non-goals: n/a: viewers, per-question operations and policy tables stay out, as constitution article R-I says
- Rows `ARBORA-OPS-R989` to `ARBORA-OPS-R990.3`: crud ARBORA-OPS-R990.1; consumers ARBORA-OPS-R989.3; config ARBORA-OPS-R990.3; observability ARBORA-OPS-R990.3; security-privacy ARBORA-OPS-R990.1; performance ARBORA-OPS-R990; deploy ARBORA-OPS-R990.3.

## Contradictions

- same-repo: `ARBORA-OPS-R916` says arbora serves no synthesized feed. C-1 the per-principal feed reads two recorded sources and invents no entry. Resolution: resolved ARBORA-OPS-R990
- same-repo: C-2 the code refuses `SCOPE_REQUIRED` for a missing scope where rows name another code: `ARBORA-OPS-R066.4`, `ARBORA-OPS-R879`, `ARBORA-OPS-R920.1`, `ARBORA-OPS-R951`, `ARBORA-OPS-R953`. Resolution: decided D-5
- same-repo: C-3 some rows name refusal codes the code never raises, for example `PLAN_STALE` in `ARBORA-OPS-R072` and `SCHEDULE_INVALID` in `ARBORA-OPS-R022.2.11`. Resolution: decided D-5
- same-repo: C-4 some code raises codes its row omits, for example `RECEIPT_MISMATCH` in `ARBORA-OPS-R051.2`, `ARBORA-OPS-R072` and `ARBORA-OPS-R896.11`. Resolution: decided D-5
- same-repo: C-5 some rows state an effect, audit class or confirmation the code does not register. Examples are `ARBORA-OPS-R870`, `ARBORA-OPS-R861.5`, `ARBORA-OPS-R861.7`, `ARBORA-OPS-R055.2` and `ARBORA-OPS-R020.4`. Resolution: decided D-5
- same-repo: C-6 some rows mark code as planned or new that already exists, for example `ARBORA-OPS-R021.4.1`, `ARBORA-OPS-R060.1` and `ARBORA-OPS-R881`. Resolution: decided D-6
- same-repo: C-7 some rows cite modules that do not exist yet: `ARBORA-OPS-R959.2` to `ARBORA-OPS-R959.8`, `ARBORA-OPS-R880`, `ARBORA-OPS-R961` and `ARBORA-OPS-R963`. Resolution: decided D-7
- same-repo: C-8 `ARBORA-OPS-R875` names `require_upgrade_admission` before attestation, but the function has no caller. Resolution: decided D-5
- same-repo: C-9 `ARBORA-OPS-R021.4.8.2` and `ARBORA-OPS-R021.4.8.3` depend on their own parent row. Resolution: resolved ARBORA-OPS-R021.4.8, since the parent is a rollup that depends on neither child
- same-repo: C-10 the refusal grammar needs an underscore, so `UNAVAILABLE`, `UNAUTHENTICATED` and `INDETERMINATE` cannot appear under `Refuses:`. Resolution: decided D-8
- cross-repo-index: C-11 rows `ARBORA-OPS-R022.3`, `ARBORA-OPS-R022.4` and `ARBORA-OPS-R024.1.1` keep historical IDs absent from the index, for example `MERISTEM-HARNESS-R019`. Resolution: decided D-9
- cross-repo-index: C-12 rows `ARBORA-OPS-R039` and `ARBORA-OPS-R041` name replaced IDs `MERISTEM-BOUNDARY-R001.2` and `MERISTEM-BOUNDARY-R001.7`. Resolution: decided D-9
- constitution: none found; every row serves through the registry and the one `invoke` chokepoint (article R-I)
- ecosystem-boundaries: none found; arbora owns the served envelope and the engine keeps every record

## Decisions

- D-1: `ARBORA-OPS-R987` is a test only. The engine contract already lists each method.
- D-2: Arbora publishes closed schemas in its live OpenAPI. The SDK generates the client types.
- D-3: The activity feed is computed at read time from two recorded sources.
- D-4: Push subscriptions live in one engine KV record per principal.
- D-5: The readiness clauses of a row follow the code. The row text keeps the owner's specified behaviour until the owning change reconciles it. The per-row differences are listed under "Row and code differences".
- D-6: A stale planned or new marker stays in place. Status is computed, so this pass changes no status marker.
- D-7: A row whose module is absent states the specified behaviour from its own text. Its clauses describe that behaviour.
- D-8: A row that refuses only an outage or identity code writes `Refuses: none.` and names the code in its outcome or failure-mode cells.
- D-9: Historical trace IDs stay as provenance. The rows bind no seam to them, so no contract needs them.
- D-10: A row may name an engine refusal code that `ENGINE_ERRORS` does not yet list. The owning change registers the code before the row is built.

## Alternatives

- A bespoke operation per code question. Rejected: the intent tools already reach every engine method, and per-question operations multiply.
- A new `tasks.*` operation family with typed results. Rejected: the existing task operations already serve the record. Typing their results breaks no reader.
- A stored activity log appended on every change. Rejected: both sources are already recorded, so a second log would be a copy.
- An engine-owned push subscription table. Rejected: the per-principal KV record already serves this shape (`ARBORA-OPS-R024.7`).

## Row and code differences

The readiness clauses follow the code. These rows state behaviour that differs from the code (D-5).

- ARBORA-OPS-R001: streaming and resubscribe already serve from the durable event cursor.
- ARBORA-OPS-R003: the harvest path is already gone from the multiplexer.
- ARBORA-OPS-R006: `load_eg_bindings` reads the engine run-time method catalog, not packaged method files.
- ARBORA-OPS-R017.1: market reads are served from `arbora/api/ops/finance.py` over the finance read port.
- ARBORA-OPS-R018.1: only the schema reads use `owl:read`. SPARQL uses `sparql:read`, and inspection uses `validation:read`.
- ARBORA-OPS-R019.1: an invisible source raises a lookup error, and the pipeline answers `INTERNAL`.
- ARBORA-OPS-R020.4: repair approval has no plan step and refuses `PRECONDITION_FAILED`.
- ARBORA-OPS-R021.1: the recommendation approval path still reads a `decide_runner` service.
- ARBORA-OPS-R021.4.9: a foreign run reads like an owned run, with every capability false.
- ARBORA-OPS-R022.1: an unbound work runner and a missing item answer `INTERNAL`, not a typed refusal.
- ARBORA-OPS-R024.4.3: no code maps `MEMSYNC_NOT_AVAILABLE` to another code.
- ARBORA-OPS-R025.1: an unknown operation and a digest mismatch raise untyped errors.
- ARBORA-OPS-R027: the parity test drives `Registry.authorized`, not the pipeline gates.
- ARBORA-OPS-R032.1: the static gate exempts two composition roots.
- ARBORA-OPS-R042.5: an engine pin without the evidence field refuses `UNAVAILABLE` and drops no evidence.
- ARBORA-OPS-R051.3: `security.evaluate` is registered as a read operation.
- ARBORA-OPS-R054.1: engine technique codes come back as `POLICY_DENIED` with an engine code detail.
- ARBORA-OPS-R055.2: the operation previews with `CONFIRMATION_REQUIRED`, since it uses plan confirmation.
- ARBORA-OPS-R060.3: the shared read helper maps the stale session cursor to `STALE_CURSOR`.
- ARBORA-OPS-R064.3: a missing `max_bins` falls back to the configured ceiling.
- ARBORA-OPS-R844.2: no batch walker exists, and the mutation query is masked whole.
- ARBORA-OPS-R855.6: without a visible `query.nl`, ranking may still pick another operation.
- ARBORA-OPS-R860.2: `Decide` runs at execution, after the plan gate, not in the preview.
- ARBORA-OPS-R860.5: the audit event holds a parameter digest and no subject or revisions.
- ARBORA-OPS-R861.8: dashboard reads use the engine catalog read, not `query.uql`.
- ARBORA-OPS-R870: `review.changeset` is registered as a read operation.
- ARBORA-OPS-R875: `require_upgrade_admission` has no caller.
- ARBORA-OPS-R876: `loops.run` and `loops.pause` read the continuation and change nothing.
- ARBORA-OPS-R882: the bus sends engine stream methods, not topic methods.
- ARBORA-OPS-R890.3: the technique measure reads a decision log aggregate.
- ARBORA-OPS-R895: no code reads `execution_class`.
- ARBORA-OPS-R898.4: decide has plan confirmation only, with no console step-up.
- ARBORA-OPS-R915.2: no gate refuses the two new heartbeat fields.
- ARBORA-OPS-R922.1: both operations read the engine schema classes.
- ARBORA-OPS-R922.3: the operation reads the engine connector run list.
- ARBORA-OPS-R989.1: an unbound task service raises an untyped error at `arbora/api/ops/agents.py:385`.

## Row corrections

- ARBORA-OPS-R007.3 named `arbora/api/mcp/intent_tools.py`, a module that does not exist. The served intent tools are built in `arbora/api/mcp/verbs.py`, so the caller chain names that file only.
- ARBORA-OPS-R915.2 named the heartbeat handler `handle_city_presence_heartbeat`. The served handler is `handle_city_heartbeat`, which R915.1 already registered, so the caller chain names that function.
- The shared caller-chain lines now name the current code. `invoke` is `arbora/api/invoke/pipeline.py:1157`, and `make_endpoint` is `arbora/api/http/routes.py:143`. The per-operation route is `arbora/api/http/app.py:255`.
- Each `file:line::symbol` reference now carries the line of its symbol definition.
- Moved modules now carry their current paths. Examples are `arbora/api/domain/agent_host/usage_ledger.py`, `arbora/fleet/credential_authority.py` and `arbora/api/domain/processes/approvals.py`.
- Renamed functions now carry their current names. Examples are `handle_process_propose`, `engine_send`, `engine_tool_order`, `handle_spec_query` and `knowledge_tool_functions`.
- `ARBORA-OPS-R069` cited `ARBORA-OPS-R920` for refusal pass-through. The pass-through row is `ARBORA-OPS-R009.11`.
- `ARBORA-OPS-R028` and `ARBORA-OPS-R897.7` named a scope generator script that does not exist. `register_served_scopes` fills the scope registry at run time.
- `ARBORA-OPS-R007.1` and `ARBORA-OPS-R067.8` had no Verification cell. Their proving test now sits in that cell.

## Review

- Author: spec-readiness author agent HAO
- Reviewer: spec-readiness reviewer agent HAO-2
- R-1: an earlier review checked the registry and scope claims against the tree. Closed by: ARBORA-OPS-R987
- R-2: D-8 audit of every row that refuses only UNAVAILABLE, UNAUTHENTICATED or INDETERMINATE found two rows whose failure-mode cells omitted the code. R880 said "refuses naming its row" and R038 said "refused" for an unauthenticated caller. Closed by: ARBORA-OPS-R880
- R-3: the R038 failure-mode cell now names UNAUTHENTICATED, as `visible` in `arbora/api/http/app.py` returns it for a failed authentication. The other D-8 rows (R036, R042.5, R051.3, R052.3, R053.3, R053.6, R009.3, R009.10, R068.2) name the code. Closed by: ARBORA-OPS-R038
- R-4: R959.10 listed MACHINE_NOT_FOUND as a refusal, but registry composition never refuses with it. The row only adds the enum member, and R959.11 owns the refusal. Closed by: ARBORA-OPS-R959.10
- R-5: R860.4 had a trigger that read as a fragment ("without ... the scope or engine admission"). It now states the three causes. The handlers exist in `arbora/api/ops/program.py` and the refusal clause adds no behaviour. Closed by: ARBORA-OPS-R860.4
- R-6: ungrounded rows R959.1 to R959.13, R961, R963 and R880 restate row text only. R959.1 matches `FleetCaller.decision` in `arbora/api/ops/_common.py`, which raises SCOPE_DENIED. Refuses codes in the others appear in their own row text or follow from the declared scope. Closed by: ARBORA-OPS-R959.6
- R-7: some Refuses codes appear only in row text and not in arbora code, for example BINDING_WIDENS_TEMPLATE (R917.2) and MEMORY_TENANT_REQUIRED (R897.4). The engine owns those refusals and arbora passes them through. Closed by: decided D-5
- R-8: first pass sampled 12 rows. It is superseded by R-9. Closed by: ARBORA-OPS-R066.4
- R-9: second pass sampled 122 of 488 leaf rows (every fourth leaf row, spread over R001 to R989). I checked each Refuses code against the cited file or the error tables, and read the handler for about 60 built rows. Retired and test-only rows had no handler to read. Closed by: ARBORA-OPS-R001
- R-10: R022.2.1 said an unknown loop refuses NOT_FOUND. The engine answers LOOP_NOT_FOUND and `ENGINE_ERRORS` keeps that code. The clause now names LOOP_NOT_FOUND. Closed by: ARBORA-OPS-R022.2.1
- R-11: R022.2.5 said an unknown loop refuses NOT_FOUND. The pause runs `AnalyticsJob.SchedulePause`, which answers SCHEDULE_NOT_FOUND. The clause now names it. Closed by: ARBORA-OPS-R022.2.5
- R-12: R847 listed UNKNOWN_OP, but registry composition never refuses with it. The pipeline raises it only when a caller names an unknown operation. The clause now says `Refuses: none.` Closed by: ARBORA-OPS-R847
- R-13: some Refuses codes appear only in their row and not in `ENGINE_ERRORS`, for example PROMOTION_NO_BASELINE (R860.4), REFERENCE_UNRESOLVED (R951) and EVAL_RUN_NOT_CLEAN_ROOM (R955). `_engine_error` fails closed on an unknown engine code, so today these surface as a contract error. Closed by: decided D-10

## Observer events: the served operation id (rows R960.1, R960.12, R975, R976)

- Finding: the id `events.list` is already served. The market data projection serves `events.list`, `events.search` and `events.get` as finance reads (`ARBORA-DATA-MARKET-R003.2`, `arbora/api/ops/finance.py`). A second operation with that id makes the registry refuse to load (`duplicate operation id`).
- Decision: the observer read is `observer.events.list`, in `arbora/api/ops/observer_events.py`. Its params, result, scope (`events:read`) and refusals are unchanged. Every row that named `events.list` for the observer log now names `observer.events.list`.
- The market `events.*` reads keep their ids; no consumer of those changes.

## Bookmark text query: the refusal code (row R979)

- Finding: `PARAMS_INVALID` is not an arbora error code. The closed set of `ArboraErrorCode` has `INVALID_ARGUMENT` for every parameter validation failure, and the invoke pipeline already answers a param model that fails validation with it before the handler runs.
- Decision: supplying both or neither of `query_embedding` and `query_text` refuses `INVALID_ARGUMENT`. The row text now says so; the exactly-one rule and every other behavior are unchanged.

## R970 and R978: engine names verified against the engine source

`graph.stats.read` first named an engine method `NodeCountBySource` that did not exist. The engine
has `NodeCount` and `EdgeCount` and neither takes a source filter, so the statistics need a new
engine method; it is specified by MEDULLA-FEDERATED-QUERY-R755 and R970 now depends on it. The
review arm of `evolution.proposals.decide` is the engine method `DecisionLogReview`, not
`DecisionLogOpReview`. The `graph` field of `Method::Sparql` and of the graph write event is
specified by MEDULLA-FEDERATED-QUERY-R740.5 and is not yet in the released engine.

## R964 and R965: the store port is specified here

`ops_admin_store` was cited by these rows but no arbora row defines a tenant-graph store and no
implementation is composed. The engine graph catalog (`ListGraphs`) is the one record of which
graphs exist and how far each is materialized, so the rows now define the arbora-owned port
`TenantGraphStore` and an in-process implementation over that catalog, and the served composition
binds it. The module of a class is the `source_id` of its `GraphSchemaClasses` term, the only owning
module the engine declares. Lifecycle is derived from materialization alone, since the engine has
no separate tenant lifecycle record.

## R973 and R977: the sources are bound by the served composition

Both rows read a service no composition bound. The incident records live in a connector, so the
source reads one named connector tool through `fleet.call` and is configured by two settings; with
none set it refuses. The desired status lives in the connector control plane, whose repository port
has no production adapter yet, so the reader is bound over an optional `connector_repository` and
answers null until one is bound.

## Computer-use session through the one door (R993)

### Sources

- The reference behaviour is the MIT-licensed open-source macOS app freefall: https://github.com/walidboulanouar/freefall — its README and docs were read in full. This section cites it here only; no row names it. The rows take from it: other agents reach a running computer-use session through one local MCP surface. That surface shares the session's safety gate. Its `freefall mcp` tools observe, run, act, decide, stop and set mode. A model picks planner, decision and realtime roles from one provider catalogue. The safety gate previews and confirms the risky actions instead of blocking everything.
- The door's own precedent rows: R007.2 and R007.3, the one confirmation mechanism (preview, plan reference, consumed plan). Also R009, the one invoke pipeline. R010, the closed error enum. R011, the six resident MCP verbs. R878, the model-profile read. R991, the proved admission, plan-gate and destructive mechanism.
- The owner requirement (lane task, 2026-12-14): the safety gate is admission with preview and confirmation for risky input. The MCP surface for other agents runs through the one door with no second MCP server. The door routes the planner, decider and realtime model roles. Admission is per session — a scoped, time-limited capability grant, not per action. Only the actions the risk decision flags need a confirmation round trip.

### Grounding

- Invoke chokepoint: `arbora/api/invoke/pipeline.py:1157` (`invoke`); the confirmation gate at `arbora/api/invoke/pipeline.py:556` (`_confirmation_gate`); rows ARBORA-OPS-R009 and ARBORA-OPS-R007.2.
- The error enum: `arbora/api/errors.py:16` (`ArboraErrorCode`), row ARBORA-OPS-R010; a new refusal code joins it with one HTTP status.
- The resident verbs: `arbora/api/mcp/verbs.py:527` (`make_verb`), row ARBORA-OPS-R011; the registry factory module loop at `arbora/api/ops/registry_factory.py:52`.
- The model-profile read precedent: `ARBORA-OPS-R878` (`models.list` reads the engine `ModelProfile` components; arbora holds no model table).
- Cross-repo seams (named on both sides): the capture and input planes are the systems-manager connector's local-control family. The axil desktop-client family serves them in the desktop host process. The plan-act loop is the meristem run family. The bounded risk decision is the medulla decision-engine family. Those sibling rows are filed on this lane's branches and named in each family's research.md.

### Assumptions

- A-30: The grant TTL default of 900000 ms matches the door's existing plan TTL scale. A session re-opens before expiry, so a long session costs one extra open. Status: decided D-30. Decision: the knob is `Fixed` and bounded; the owner may adjust by row edit.
- A-31: The budget numbers (p95 50 ms, p99 100 ms for grant issue) are proposals. The grant issue is one in-process record write plus the pipeline's own steps. It must stay an order of magnitude under the engine's 25 ms command-dispatch budget it enables. Status: decided D-31. Decision: file the numbers as bench thresholds now. The bench fails above them with no ratchet. The owner may adjust by row edit.
- A-32: The session's operation set is closed at the six operations named in R993.1 and R993.3. A seventh operation is a new child row, not a widening of these. Status: decided D-32. Decision: the census test pins the set.

### Gap sweep

- crud: R993.1 (the grant record), R993.4 (the binding record); the operations write through the session's engine surface, never a local store.
- consumers: the axil desktop host holds the grant and runs the session. Other agents drive it through the resident verbs. The understory phone client approves the flagged actions (its own family rows).
- config: one `Fixed` knob (`computer.session_grant_ttl_ms`); the scope and the refusal code join the registry and the error enum.
- docs: the family quickstart names the session operations.
- observability: one audit reservation per confirmed risky action through the R009 audit step; the grant state is the session's status read.
- security-privacy: the grant binds the verified tenant and principal. The door holds no key and no risk table. The frames and the utterances never pass the door (the hosts submit them as the engine's session facts).
- performance: R993.1's bench holds the issue budget; the zero-round-trip rule for unflagged actions is the near-real-time guarantee the owner filed.
- deploy: the operations are registry registrations; no new service or port.
- non-goals: the door decides no risk, plans no task and captures nothing itself; those are the sibling repos' rows.

### Contradictions

- same-repo: none found for R993. The one confirmation mechanism (R007.2) and the one invoke pipeline (R009) already own the admission and confirmation shape. The new rows add no second path.
- cross-repo-index: none found with pipelines-hook spec-id-index. The sibling rows are named on both sides in the prose and in this section.
- constitution: none found. `R-I` (one door, no policy table) holds — the door forwards the engine's risk answer and holds no risk table.
- ecosystem-boundaries: none found; the door admits, confirms, audits and routes; the engine decides; the hosts act.

### Alternatives

- Per-action admission at the door. Rejected: the owner's near-real-time requirement makes admission per session. A per-action door call puts the host's hot loop behind a server hop the reference does not have.
- A second MCP server for the session tools, as the reference runs. Rejected: the door's boundary is one door. The session operations are registry operations behind the resident verbs, and the census test fails a second server.
- The door holding the risk policy to decide confirmation itself. Rejected: the engine's bounded decision family owns the risk answer (its own rows), and constitution `R-I` forbids a policy table here.

### Review

- Author: the voice-screen-specs lane
- Reviewer: independent review lane (spec-review), review before merge
