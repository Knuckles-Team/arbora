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
| Compile a workflow into one JSON program that runs atomically | `ARBORA-A2A-R043` (the graph of a run) and `ARBORA-RELEASE-R003.4.1` | Covered |
| Iterate a step over a computed list, with one write per target | none | Withdrawn: the agent of a step does it |
| Operations as `{"@op": ..., "args": ...}` forms with nested calls | `ARBORA-RELEASE-R003.4.5` (`$ref` bindings between tool steps) | Covered in a different shape: a validated DAG, not nested forms |
| No transactions: effects already done stay done | `ARBORA-RELEASE-R003.4.11` (earlier calls stay done) | Covered |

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
- Memory and fact writes: `participant.turn.append` sends `MemoryRemember` in `arbora/api/ops/participants.py`; the generic `eg.*` pass-through reaches `SupersedeEdge`, `InvalidateEdge` and `UnifiedQuery` (`arbora/api/invoke/pipeline_services.py`); no intent-level wrapper exists. Rows `ARBORA-OPS-R897.9` and `ARBORA-OPS-R897.10`.
- Onboarding: `ensure_tenant_graph` (`arbora/semantic_provisioning.py`), `fleet.servers.register`, `agents.library.create` and `agents.run` exist as separate operations; no operation joins them. Row `ARBORA-OPS-R898.9`.
- Receipts: `ARBORA-OPS-R070.1` binds a proposal, an operation and a principal, and `ARBORA-OPS-R993` forbids the proposer as approver.
- Standing authorizations: `ARBORA-OPS-R867.3` admits any ordinary write, so a send needs an effect that it cannot hold.
- Workspace rows `ARBORA-OPS-R946` to `ARBORA-OPS-R946.10`: file entries `arbora/api/ops/workspace_files.py:1` (`ARBORA-OPS-R910`). Retired manifest `arbora/api/ops/workbench.py:1` (the deleted `ARBORA-HOST-R032`). Fleet call path `arbora/api/ops/fleet.py:510` (`handle_fleet_call`). Destructive write pattern `ARBORA-OPS-R848.2`. Checkout stream `arbora/api/http/checkout.py:215` (`make_checkout_endpoint`). Registry enums `arbora/api/registry/spec.py:26` (`Effect`), `:40` (`Confirm`), `:60` (`Idempotency`), `:73` (`AuditClass`). Per-principal record `arbora/api/ops/preferences.py:25`. Elevation `ARBORA-IDENTITY-R001`, `ARBORA-IDENTITY-R019`, share grants `ARBORA-IDENTITY-R651`. Anonymous mode `ARBORA-IDENTITY-R004`. Revocation `ARBORA-IDENTITY-R008.2`.
- Cross-repository rows of the workspace rows: `RM-WORKSPACE-HOST-R002.2`, `RM-WORKSPACE-HOST-R005.5`, `RM-WORKSPACE-PROCESSES-R005.2`, `RM-WORKSPACE-PROCESSES-R006.1`, `SCION-CONNECTOR-CONTROL-R962.1`, `.3` and `.4`, `MEDULLA-SCM-R020.2` and `.3`. Contracts: `contracts/workspace-ops.md`, `contracts/workspace-host.md`, `contracts/engine-changesets.md`.

## Assumptions

- A-1: The registry lists each engine method from the contract with no arbora code. Status: decided D-1. Decision: `ARBORA-OPS-R987` is a test only and adds no operation.
- A-2: The phone app needs the task operations typed, not new task operations. Status: resolved-by-fact ARBORA-OPS-R967. Decision: rows `ARBORA-OPS-R989` to `ARBORA-OPS-R989.2` declare closed results for the existing operations and keep the `value` envelope.
- A-3: Client TypeScript types are generated outside arbora. Status: decided D-2. Decision: arbora publishes closed schemas in its live OpenAPI and commits no type file. The SDK generates the types (`contracts/agent-task-types.md`).
- A-4: The activity feed needs no new store. Status: decided D-3. Decision: `ARBORA-OPS-R990` computes the feed at read time from the task store and the elevation list.
- A-5: Push subscriptions are records of one principal. Status: decided D-4. Decision: one engine KV record per principal, namespace `push_subscriptions`, as `ARBORA-OPS-R024.7` does for preferences. Arbora keeps no copy.
- A-6: Every served operation reaches its handler only through `invoke`. Status: resolved-by-fact `arbora/api/invoke/pipeline.py:1157`. Decision: failure-mode authz cells cite `ARBORA-OPS-R009` for rows without their own authz rule.
- A-7: Refusal codes come from the closed `ArboraErrorCode` set or the engine contract. Status: resolved-by-fact `arbora/api/errors.py:17`. Decision: a row names only codes in that set, in the engine contract, or already in its own text.
- A-8: The engine rows `MEDULLA-DURABLE-KERNEL-R078.2` and `MEDULLA-DECISION-ENGINE-R700.8` land before rows `ARBORA-OPS-R897.9` and `ARBORA-OPS-R897.10` leave SPECIFIED. Status: decided D-11. Decision: the seams are in `contracts/as-of-time-unit.md` and `contracts/contradiction-review.md`.
- A-9: Email through the campaign capability is the only dispatch channel that has a provider at the start. Status: decided D-16. Decision: the call and text channels keep their rules, and `outreach.send` refuses them with `CAPABILITY_UNAVAILABLE` until a provider declares them.
- A-8: A browser cannot set a header on a WebSocket upgrade. Status: decided D-11. Decision: `workspace.channel.open` returns a one-use `channel_id`, valid 30 s, and the upgrade presents it.
- A-9: The open extension registry may limit automated installs. Status: decided D-12. Decision: the host throttles registry requests to 1 per second, and `ARBORA-OPS-R946.9` records the digest it admitted.
- A-10: The four file operations of `ARBORA-OPS-R910` and the file entries of `ARBORA-OPS-R946.1` share names. Status: decided D-13. Decision: one registry entry per name; the R946.1 entry gains `workspace_id`.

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
- Rows `ARBORA-OPS-R897.9`, `ARBORA-OPS-R897.10` and `ARBORA-OPS-R898.9`: crud ARBORA-OPS-R897.9; consumers ARBORA-OPS-R898.9; config n/a: the operations add no setting; observability ARBORA-OPS-R897.9; security-privacy ARBORA-OPS-R897.10; performance ARBORA-OPS-R897.9; deploy n/a: no deployment change; docs ARBORA-OPS-R898.9.
- Rows `ARBORA-OPS-R946` to `ARBORA-OPS-R946.10`: crud ARBORA-OPS-R946.1. Consumers ARBORA-OPS-R946.6. Config ARBORA-OPS-R946.7. Observability ARBORA-OPS-R946.3. Security-privacy ARBORA-OPS-R946.4. Performance ARBORA-OPS-R946.2. Deploy n/a: the rows add registry entries and two route modules to the served composition. Non-goals n/a: arbora runs no process and holds no file.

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
- same-repo: C-13 `ARBORA-OPS-R897` says arbora decides nothing about memory, and the new rows add intent wrappers. Resolution: resolved ARBORA-OPS-R897.9, since the wrappers forward to the engine and add no rule.
- same-repo: C-14 `ARBORA-OPS-R910` serves `workspace.files.*` from one configured root, and `ARBORA-OPS-R946.1` serves the same names through a host. Resolution: decided D-13
- same-repo: C-15 the plan listed `editor-context` among the browser-local answers, and `ARBORA-OPS-R946.5` serves the context. Resolution: resolved ARBORA-OPS-R946.5
- cross-repo-index: C-16 the deleted `ARBORA-HOST-R032` named the consumer `OVERSTORY-APPS-R001.4`. Resolution: resolved ARBORA-OPS-R946.6, with the alias in `.config/spec-aliases.toml` and the new consumer `OVERSTORY-IDE-R001.1` in `contracts/workspace-ops.md`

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
- D-11: The memory and fact operations are intent-level wrappers over existing engine methods and add no engine method; `query.as_of` wraps the `AS OF` stage so a caller never writes the stage or the time unit. The operations take the graph from the verified session and have no `graph` param.
- D-12: `contradiction.resolve` is `Confirm.NONE` because it closes an interval and deletes nothing, so history stays readable `AS OF`; `fact.supersede` and `fact.invalidate` keep `Confirm.PLAN` because a caller names the edge directly.
- D-13: `onboard.first_agent` composes four registered operations and adds no engine method, so each step passes the door's admission and audit.
- D-14: Design of `ARBORA-OPS-R200`. Owner: `arbora/api/ops/outreach.py` (new). Cohesion: the preview, the approval binding, the second check and the opt-out change together. Dependency direction: the handler calls the engine rule and the campaign capability and names no connector. Interface depth: three operations. Special cases: a reply in a thread of the prospect. State: the message lifecycle in the engine and the receipt machine. Environment: no secret is read by the handler.
- D-15: The send has the effect destructive, because a sent message cannot be taken back.
- D-16: Email through a campaign provider is the first dispatch channel.
- D-17: Gap sweep of this extension: crud: `ARBORA-OPS-R200.1`; consumers: `ARBORA-OPS-R200.4`; config: n/a: the rule record of the engine holds the parameters; docs: n/a: the operation descriptions state the gate; observability: `ARBORA-OPS-R200.6`; security-privacy: `ARBORA-OPS-R200.6`; performance: `ARBORA-OPS-R200.1`; deploy: n/a: no new workload; non-goals: n/a: no message is sent without a person.
- D-18: The send switch (`ARBORA-OPS-R200.7`) is a setting and not an approval, because it covers every campaign. The rules are general and not legal advice, so a person reviews them before the first send.
- D-11: Admission by a one-use `channel_id` from `workspace.channel.open`, because a browser sets no upgrade header.
- D-12: The host throttles registry requests and the admission record keeps the digest.
- D-13: R910 and R946.1 share one registry entry per name. The R946.1 handlers replace the R910 handlers when the entry gains `workspace_id`.
- D-14: The root variant of the file operations adopts the host's codes (`FILE_NOT_FOUND`, `FILE_CONFLICT`, `FILE_TOO_LARGE`), `PATH_ESCAPE` and the `if_match` precondition. One operation name then has one refusal set and one shape. This is a hard cutover with no alias.
- D-15: The channel ticket travels as a WebSocket subprotocol, not in the URL, so access logs never hold it. A reused or expired ticket refuses `CHANNEL_STATE_ILLEGAL`.
- D-17: The rows of other repositories keep their own text until their reviewers fix them. The orchestrator received the list in R-25.
- D-18: The door owns the tool-pack fetch and hash and the checkout reference. The repository manager owns the rows, in the workspace host, that load an admitted pack by digest. It also owns the rows that hand the checkout reference to the door. The orchestrator received both in R-32 and R-34.
- D-16: `workspace.changeset.list` calls the engine method `ListDrafts` of `MEDULLA-SCM-R020.1` and returns summaries only. It supersedes the earlier UQL read.

## Alternatives

- A bespoke operation per code question. Rejected: the intent tools already reach every engine method, and per-question operations multiply.
- A new `tasks.*` operation family with typed results. Rejected: the existing task operations already serve the record. Typing their results breaks no reader.
- A stored activity log appended on every change. Rejected: both sources are already recorded, so a second log would be a copy.
- An engine-owned push subscription table. Rejected: the per-principal KV record already serves this shape (`ARBORA-OPS-R024.7`).
- A specialist memory engine resolves a contradiction inside its ingest call, with a model picking the edges to invalidate and the facts closed by timestamp. Rejected: we keep detection and ranking in the engine and serve the review, where a reviewer or an agent decides through `contradiction.resolve` and the decision can be an abstain. Targets: a resolve is one engine batch, so p95 <= 120 ms per call at the door bounds the engine batch (<= 25 ms by the provider row) plus the door.
- A bespoke operation for each memory question. Rejected: five intent operations over existing methods cover recall, remember, supersede, invalidate and as-of, and the six intent tools already route them.
- A hosted onboarding wizard that holds its own state. Rejected: one operation over four registered operations keeps one audit path and one receipt record.
- Tighter as-of numbers than the engine time of 60 ms for a 10^5-edge neighbourhood plus a door overhead of 15 ms. Rejected: no measurement supports them, and a measurement on this platform replaces the starting default.
- A second approval system for campaigns. Rejected: the inbox and the receipt exist.
- Eligibility at the preview only. Rejected: an opt-out can arrive between the approval and the send.
- A host-side interface for each interface. Rejected: the three interfaces would hold three admission paths. One door keeps one.
- A second WebSocket server beside the door. Rejected: it would need a second admission mechanism. The channel route calls `invoke` for admission.
- Keep the remote workbench manifest and add operations beside it. Rejected: two manifests describe one host. `workspace.capabilities.get` replaces it.
- Arbora chooses the affected tasks. Rejected: the engine already holds the code graph and the gate selection (`MEDULLA-SCM-R020.3`).

## Row and code differences

The readiness clauses follow the code. These rows state behaviour that differs from the code (D-5).

- ARBORA-OPS-R001: streaming and resubscribe already serve from the durable event cursor.
- ARBORA-OPS-R003: the harvest path is already gone from the multiplexer.
- ARBORA-OPS-R006: `load_eg_bindings` reads the engine run-time method catalog, not packaged method files.
- ARBORA-OPS-R017.1: market reads are served from `arbora/api/ops/finance.py` over the finance read port.
- ARBORA-OPS-R018.1: only the schema reads use `owl:read`. SPARQL uses `sparql:read`, and inspection uses `validation:read`.
- ARBORA-OPS-R019.1: an invisible source raises a lookup error, and the pipeline answers `INTERNAL`.
- ARBORA-OPS-R020.4: repair approval has no plan step and refuses `PRECONDITION_FAILED`.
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
- Reviewer: reviewer-arbora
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
- R-14: rows `ARBORA-OPS-R897.9`, `ARBORA-OPS-R897.10` and `ARBORA-OPS-R898.9` need an author-independent read against the implementation-ready table before landing. Closed by: ARBORA-OPS-R897.9
- R-14: R910 refused `NOT_FOUND`, `WRITE_CONFLICT` and `PAYLOAD_TOO_LARGE`, while R946.1 and the host use `FILE_*`, and R946.1 and two contracts said `PATH_ESCAPES_ROOT`. R910 now names the `FILE_*` codes and `PATH_ESCAPE`, and the bound test is `test_write_conflict_on_stale_if_match`. Closed by: decided D-14
- R-15: R910 gave write and delete `Effect.WRITE` and idempotency by digest, and its params used `expected_modified_at`. R946.1 sets `KEY_REQUIRED`, a plan for delete and the host `if_match`. R910 now defers to R946.1 for both. R910 names R946.1 in prose only, so no dependency cycle forms. Closed by: ARBORA-OPS-R910
- R-16: `workspace.changeset.list` was missing from R946.1, the contracts and the journey. It now has a source (the draft nodes of `MEDULLA-SCM-R020.1`), a bound of 100 and a place in `.10`. Closed by: decided D-16
- R-17: The channel ticket had no refusal code for reuse or expiry. It had no way to present it without a URL. It had no `session_id` for a resume. R946.2 and the SDK contract now define all three. Closed by: decided D-15
- R-18: R946.8 and the engine contract said `PreviewImpact` takes a diff, and `AcceptHunks` lacked `message` and `idempotency_key`. `MEDULLA-SCM-R020.2` and `.3` take `{draft_id, hunk_ids?}` only. The rows and the contract now match. Closed by: ARBORA-OPS-R946.8
- R-19: R946.1 listed `workspace.channel.open` under scope `workspace:exec` for every kind, and listed `.8` and `.9` operations as its own. It now names the scope per kind and points to `.2`, `.8` and `.9`. Closed by: ARBORA-OPS-R946.1
- R-20: R946.1 listed 11 refusals and emitted at least 25 codes. It now lists every host and engine code it passes through, and adds `RECORD_INVALID` and `HOST_CONTRACT_UNSUPPORTED` for the answer check. The bound test asserts both. Closed by: ARBORA-OPS-R946.1
- R-21: R946.6 deleted `workbench.py` but left the two `workbench` task families of the first-try evals, which name the deleted operations. R946.6 now deletes them. Closed by: ARBORA-OPS-R946.6
- R-22: R946.5 let "agent principals the owner granted" read the context, with no grant mechanism. It now uses the delegated caller flag of the invoke pipeline and the redactor of `ARBORA-OPS-R042.2`. Closed by: ARBORA-OPS-R946.5
- R-23: The reach of a desktop-local host was unstated. R946.1 and `contracts/workspace-host.md` now say arbora never dials a client machine and name the reverse tunnel. Closed by: ARBORA-OPS-R946.1
- R-24: `SCION-CONNECTOR-CONTROL-R962.1` lacked `secret_bearing`, so terminal frames had no log rule. R946.2 now binds log and trace behaviour to it. Closed by: ARBORA-OPS-R946.2
- R-25: The workspace host rows, its contract and the editor package contract still say `PATH_ESCAPES_ROOT`. The package contract still uses the singular `workspace` segment in the channel route. It lacks `workspace.changeset.list` and `session_id`. It lists `registry_digest` in `WorkspaceCapabilities`, which R946.6 does not. Closed by: decided D-17
- R-26: `MEDULLA-SCM-R020.1` has no list method, so R946.1 reads the draft nodes by UQL. A dedicated list method would also apply path grants. Closed by: decided D-16
- R-27: R946.1 read the drafts by UQL, but `MEDULLA-SCM-R020.1` now serves `ListDrafts`, which also applies the author and path rules. R946.1 calls `ListDrafts` and the contract lists it. Closed by: ARBORA-OPS-R946.1
- R-28: `workspace.changeset.accept_hunks` called `SubmitChangeset`. It now calls `AcceptHunks{draft_id, hunk_ids, message, idempotency_key}`. `contracts/engine-changesets.md` lists `SubmitDraft`, `GetDraft`, `ListDrafts`, `DiscardDraft`, `AcceptHunks`, `PreviewImpact` and `RunDraftGates`. Closed by: ARBORA-OPS-R946.1
- R-29: R946.8 called `PreviewImpact` only and never `RunDraftGates` (`MEDULLA-SCM-R020.4`, S2). It now runs the native gates through `RunDraftGates` and the tests on the host. Closed by: ARBORA-OPS-R946.8
- R-30: `workspace.vcs.*` had no route. They now call `rm_workspace_vcs` (`RM-GOVERNANCE-R040.2`) through `fleet.call`, with a contract line in `contracts/workspace-host.md`. The fence token stays server side. Closed by: ARBORA-OPS-R946.1
- R-31: R946.3 wrote terminal receipts while `RM-WORKSPACE-HOST-R005.3` serves events for a door pull. The door pulls `workspace_audit_list` and writes every receipt itself, keyed by event id. Closed by: ARBORA-OPS-R946.3
- R-32: R946.9 said the host fetches and hashes a tool pack, and no host row owns that. The door now fetches and hashes, and writes the admission receipt. Closed by: decided D-18
- R-33: R946.2 depended on a host file row for the channel declaration. It now depends on `RM-WORKSPACE-PROCESSES-R006.1`. Closed by: ARBORA-OPS-R946.2
- R-34: the repository-manager contract keeps `checkout_id` and `fence_token` with arbora, but the host allocates the checkout. Its rows say the record holds no token. Closed by: decided D-18
- R-35: R946.1 did not say where `checkout_id` and `fence_token` come from. The handler now calls the host tool `workspace_checkout_ref` before each `rm_workspace_vcs` call, keeps the pair for that call only. It never returns, logs or traces the pair. Closed by: ARBORA-OPS-R946.1
- R-36: `contracts/engine-changesets.md` omitted `PATH_READ_DENIED`, `REVISION_NOT_ON_CHAIN` and the `paths` form of `PreviewImpact` (`MEDULLA-SCM-R020.3`, `.4`). The contract, R946.1 and R946.8 now carry them. Closed by: ARBORA-OPS-R946.8
- R-37: R946.9 said the host load tool was not in a connector row. `RM-WORKSPACE-HOST-R005.6` now defines `workspace_packs_load`, and R946.9 calls it after the digest matches. Closed by: ARBORA-OPS-R946.9
- R-38: `contracts/engine-changesets.md` said `CHANGESET_INVALID` meant "an empty or unknown `hunk_ids` list". The engine contract lists more conditions. The contract now lists them per method: `AcceptHunks`, `PreviewImpact`, `ListDrafts` and `SubmitDraft`. A Stale hunk is `HUNK_STALE`. Closed by: ARBORA-OPS-R946.1
- R-39: R946.1 and R946.8 did not state the bounds of the engine request. R946.1 now states the `ListDrafts` limit (0 or over 200 refuses) and that `.propose` and `.accept_hunks` keep the engine bounds. R946.8 states the same for its engine calls. Closed by: ARBORA-OPS-R946.8
- R-40: The refusal codes of R946.x lived in arbora prose lists with no shared owner. `SCION-CONNECTOR-CONTROL-R025.10` is now the one registry. Every `Refuses:` code of R946.1 to R946.10 is an entry there. R946.1 and the engine contract cite it and add no second list. Closed by: ARBORA-OPS-R946.1
- R-41: `INVALID_ARGUMENT` is registered with owner arbora, so R946.1 keeps it. `NOT_FOUND`, `PAYLOAD_TOO_LARGE` and `WRITE_CONFLICT` are registered as legacy file codes. No R946.x row emits them, and R910 uses the `FILE_*` codes. `PATH_ESCAPES_ROOT` appears only in historical notes here. Closed by: ARBORA-OPS-R910
- R-42: Nothing ran the registry conformance command over the arbora specs. Task T828 adds `python -m scion_sdk.refusals.conformance specs` to the spec gate. Closed by: ARBORA-OPS-R946
- R-43: The wording pass found sentences over 20 words in our rows and contracts. They are now split. Lists of identifiers and caller chains stay as written. Closed by: decided D-14
- R-44: R910 answered an unset root `UNAVAILABLE`, and R946.8 owned no source for `CAPABILITY_ABSENT`. R910 now refuses the registered `CONFIGURATION_MISSING` with the setting named. The SDK registry owns both codes. Closed by: ARBORA-OPS-R910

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

## R070.2 and R945.8: one approval for a named group of calls

Every change of an outside system counts as destructive, so each call needs a person. A person who
approves fifty equal comments one after the other stops reading them. A group approval replaces
these with one decision that states who, what, where, how often and until when. The price is that
nobody reads the single text before it is sent.

- Decision: the group approval is a governed action with a scope, and each call is a counted child. Rejected: a file of grants, a lease with its own counter and an extended standing authorization, because each is a second record of an approval.
- Decision: the forbidden consequences come from the declaration of the connector. Rejected: words in tool names, because a name proves nothing.
- Decision: every argument of a call is listed as limited or free. Rejected: checking the limited arguments only, because an argument that the person did not see could change the meaning of the call.
- Decision: a new connector version ends the grant, also with equal tool definitions, because the code behind the tools changed.

| Attack or fault | What stops it | What remains |
|---|---|---|
| An agent approves for itself | The engine accepts only a person, undelegated, with a second factor at most 300 seconds old, on every path (MEDULLA-ORCH-VOCAB-R821.16) | A stolen operator session with a fresh second factor |
| An agent asks until a person agrees | An agent cannot name itself; 5 open requests for each proposer | A careless decision |
| A delegated token or a sub-agent uses the grant | The scope names one principal and its session kind | Two programs that share one service identity share the grant |
| An argument that the person did not see changes the call | A call with an argument that is not listed needs a single approval; a JSON text of further arguments can never be listed | A free argument is free; the preview shows it |
| A default does something else than expected | A limited argument must be present in the call | A default that the connector does not declare |
| The address is bent to another target | A text argument that is not declared content refuses dot segments, encoded dots and slashes, backslashes, control characters, `?` and `#` | None known; the connector library checks the address again |
| A file is written that runs with rights of its own | The declaration names the argument that avoids the consequence, for example the path or the branch, and the scope must limit it | The tests of a branch may run; the person must know the target |
| A comment starts automation in the outside system | The preview says so for each tool with free text | Remains; do not grant comments on such a target |
| An agent that read hostile text publishes private data | Argument screening, the count and the end time | Remains; this is the main price on a public target |
| A tool changes after the approval | The definition digest over all granted tools and the package version | A change inside the outside service |
| A connector declares too little | A missing or unknown declaration is never grantable; values are reviewed with the effects | A false declaration that passed the review |
| A tool calls another tool of its connector | The declaration covers everything that the outer call leads to | As above |
| Two calls at the last use | The engine checks and counts in one transaction | None |
| Revocation during a call | The engine orders the revocation and `begin` | A call that had begun completes |
| Another tenant | The grant reads as absent | None |
| The engine does not answer | The call refuses | Unattended work stops |

## Emergency stop, review list and modes (ARBORA-OPS-R022.2.24 to ARBORA-OPS-R022.2.33, ARBORA-OPS-R918.61 to ARBORA-OPS-R918.71)

- Decision: the engine holds the state of the stop and refuses the grant of work in the same transaction. Rejected: pausing each schedule and cancelling each run from arbora, because new work can start between two steps and a restart loses the rest.
- Decision: a second check stands directly before each outgoing call. The engine cannot see a call that a running worker is about to send.
- Decision: a process without a fresh state refuses agents and lets people pass. The stop is for agents; a person must be able to repair the installation.
- Decision: the host file can only stop. It works without the engine, and a file that cannot be read also stops.
- Decision: nothing is chosen at the lift. A person who stopped in a hurry must not start by accident what they wanted to end.
- Decision: a taken item is a courtesy between people. The lease transition alone prevents a second decision, so a lost take record is never a risk.
- Decision: events carry no content. A stream then leaks nothing when a role is taken away, and one read keeps the masking rules in one place.
- Decision: the name of the mode must be typed. A plain yes makes the second switch look like the first one.
- Rules for two people cannot be satisfied today, because `ApprovalAuthority` records one person. No rule that arbora seeds asks for two; only `approvals.rules.set` can. `ARBORA-OPS-R918.3.1` closes this before the review list.
- Decision: the first of two approvals leaves the lease open, and the second moves it. Rejected: two leases for one act, because the act then has two states that can differ.
