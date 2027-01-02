# ARBORA-FLEET — Fleet catalog, intent tools, and policy safe reload

Part: arbora.fleet — Fleet Catalog and Tools

**Spec ID:** ARBORA-FLEET

**Owner:** arbora

This specification defines architecture and acceptance; it does not establish deployment or completed acceptance.
**Scope IDs:** ARBORA-FLEET-R001, ARBORA-FLEET-R002, ARBORA-FLEET-R003, ARBORA-FLEET-R004, ARBORA-FLEET-R005, ARBORA-FLEET-R006, ARBORA-FLEET-R007, ARBORA-FLEET-R008, ARBORA-FLEET-R009, ARBORA-FLEET-R010, ARBORA-FLEET-R011, ARBORA-FLEET-R012, ARBORA-FLEET-R013, ARBORA-FLEET-R014, ARBORA-FLEET-R015, ARBORA-FLEET-R016, ARBORA-FLEET-R017, ARBORA-FLEET-R018, ARBORA-FLEET-R019, ARBORA-FLEET-R020, ARBORA-FLEET-R021, ARBORA-FLEET-R022, ARBORA-FLEET-R051, ARBORA-FLEET-R023, ARBORA-FLEET-R024, ARBORA-FLEET-R025, ARBORA-FLEET-R029, ARBORA-FLEET-R026, ARBORA-FLEET-R027, ARBORA-FLEET-R028, ARBORA-FLEET-R030, ARBORA-FLEET-R031, ARBORA-FLEET-R032, ARBORA-FLEET-R033, ARBORA-FLEET-R034, ARBORA-FLEET-R035, ARBORA-FLEET-R160, ARBORA-FLEET-R161.

## Outcome

An authenticated caller can discover only usable arbora operations and fleet items, load a bounded subset as native MCP tools, execute every action through the same typed authority and audit path, and refresh the catalog without a partial generation becoming visible. An external contributor can build and test this from a clean checkout using fixtures and local processes; a live shared environment is an optional release proof, not a prerequisite for source contribution.

A source commit, a green unit test, or a prior label does not establish completed acceptance.
Record evidence for each deliverable in the evidence table below.
Record unresolved design decisions and any dependency, owner, and retry condition that prevents the next acceptance step.

## User stories and acceptance

### User Story 1 - Find and load only the tools I may use (Priority: P1)

A caller asks `find` or `find_tools` for a capability, receives only items it is authorized to see, and loads them into its session with `load_tools`, within the session cap.

**Given** an authenticated caller with the exact `mcp:discover` and `mcp:delegate` scopes, **When** the caller finds and loads a tool, **Then** a native forwarder with the child input schema is mounted and a list-change notification is sent.

### User Story 2 - A connector onboards itself on connect (Priority: P1)

A connector that connects through the fleet has its tools, prompts, skills, resources and ontology captured and imported by one idempotent pass, with no operator call.

**Given** a new connector registered in the fleet configuration, **When** its handshake completes, **Then** one onboarding pass imports its pack and the catalog reports its surface counts and release.

### User Story 3 - Catalog refresh never serves a partial generation (Priority: P2)

An operator reloads the catalog and either the whole validated candidate is published or nothing changes.

**Given** a candidate catalog with a digest mismatch, **When** `fleet.catalog.reload` runs, **Then** the reload refuses and the active generation is unchanged.

### User Story 4 - Write-back and provisioning run under gates (Priority: P2)

A write-back commit or an instance provisioning call is previewed, approved and replayed safely through the shared invoke pipeline.

**Given** a confirmed plan bound to the commit operation, **When** the commit is replayed after a restart, **Then** the original receipt is returned and nothing is applied twice.

## Edge Cases

- A live registration without a current server component is an onboarding state, not tampering; the reader skips it and admits the others.
- An empty unscoped catalog search is refused with `INVALID_ARGUMENT` before the gateway runs.
- A child restart that loses the session id is treated as a dead session and the relay read retries once.
- A capture or import failure never blocks serving the connector's tools.
- A pack import that would withdraw more than half of a published surface needs the operator's mass-withdrawal approval.
- A second capacity denial for the same run fails closed.

## Assumptions

- The engine owns facts, decisions and catalog storage; Arbora owns the registry, the intent tools, the fleet gateway and onboarding.
- Connectors depend on the SDK only and publish their own declarations at connect time.
- Rows marked planned in `test-spec.md` have no running test yet; their callers and shapes name where the code will be wired.

## Functional contract

1. **One registry.** The operation registry owns stable IDs, typed input/output, effect, exact caller scopes, principal rules, executor, confirmation, audit class, permitted surfaces, and binding. Every wire-callable engine method is covered by exactly one generated or curated operation, or by a reviewed exclusion with a reason. A deterministic canonical registry digest identifies the active generation. No public tool, HTTP action, or A2A operation bypasses the registry.
2. **Ten resident MCP tools.** The six intent verbs are `find`, `ask`, `why`, `write`, `act`, and `manage`; the four fleet tools are `find_tools`, `load_tools`, `unload_tools`, and `multiplexer_status`. The server fails startup if any resident tool is missing. `find_tools` with `browse=true` replaces a separate `list_catalog`. Old skill/prompt harvesting and granular arbora tool registration are removed after the replacement is served. FastMCP 4 capabilities used for native tools, prompts, resources, templates, and Skills-over-MCP must be verified by local protocol tests.
3. **One filtered catalog.** Search covers fleet tools, prompts, resources, resource templates, agent skills, and connector pack items. Each item has stable identity, kind, source server or pack, schema/body digest, required scopes, effect, generation, and availability. `find` and `find_tools` rank the same authorized set. The HTTP registry/catalog and A2A discovery expose equivalent authorized items. A query may include kind/server filters, pagination, and a context budget. Natural language resolution uses generated descriptors, tenant/policy-partitioned outcome feedback, a bounded cache, and preview for mutations. It cannot authorize a mutation by ranking alone.
4. **Session loading.** `load_tools` mounts native forwarders with the child input schema and sends list-change notifications. Loaded items are session-scoped; default cap is 64, hard cap 256; default idle expiration is one hour. Over-cap loading returns `LOAD_CAP_EXCEEDED` with loaded-item details or uses explicit least-recently-used eviction. Unload can target items, server, kind, or all. A result includes a callable name, schema, and `act`/`fleet.call` fallback for clients that ignore notifications. Connector items return their typed operation instead of a fake native tool.
5. **Exact authority on every path.** Discovery, load, and call each require an authenticated principal, exact `mcp:discover` or `mcp:delegate` scope as applicable, item scopes, principal rules, and a narrowing-only Eunomia decision. `admin` and `kg:admin` do not imply fleet scopes; stdio and local modes still have a real scoped principal. Unknown tools deny by default. With Eunomia disabled, exact scope filtering remains. With Eunomia enabled but unavailable, the operation fails closed. Policy revision or scope revocation invalidates loaded visibility before the next call and emits list-change.
6. **One invocation chokepoint.** Native forwarders, intent verbs, HTTP, and A2A call the same `invoke` pipeline. Child calls use the caller's delegated credential. A service-credential child requires a declared domain scope, caller subject-read check, owner-stamped audit, and an explicit service executor. A child tool that does not say whether it is destructive counts as destructive; `readOnlyHint` is READ, `destructiveHint: false` is WRITE, a destructive effect requires a preview/plan confirmation, and admin-class effects require console step-up. Caller-supplied authority fields are rejected. Engine error codes are preserved in a stable envelope.
7. **Atomic catalog refresh.** The callable registry operation `fleet.catalog.reload` reads and validates a candidate catalog, all referenced bodies and schemas, server identity bindings, and policy metadata. Its typed request is `{expected_active_digest?: string, dry_run: bool = false, idempotency_key: string}`; only a caller with exact `fleet:control` and `mcp:admin` may publish. Its result includes prior/candidate/active generation IDs and digests, changed counts by kind, drain deadline, trace ID, and outcome. Duplicate, malformed, stale, missing, deleted, or digest-mismatched assets cannot publish a partial generation. It publishes a complete new generation atomically, retains the last known good generation on failure, drains in-flight calls within a bounded deadline, and emits ordered delta receipts for changed tools, prompts, resources/templates, and skills. A shared trace ID connects request, generation swap, notifications, and durable re-ingestion. Multi-replica convergence is observed by generation/digest; a replica that cannot reach the active generation reports degraded and does not serve a mixed catalog.
8. **Connector/pack integration.** Connector SDK manifests and verified runtime MCP server identities are used as inputs. Package names, transport keys, and MCP runtime names are distinct fields. Tool schema fingerprints are computed from actual served schemas, never empty placeholders. Pack annotations carry capability, schema digest, modality, cost, latency, and effect. SQL/market-data and telemetry connectors are catalog items only after certification and policy checks. D18 write-back is a typed, previewed, idempotent operation. It must not be exposed as an unguarded child tool.
9. **Fleet operations.** Agent/A2A, browser, run admission, and fleet calls are typed operations. Capacity admission is all-or-nothing; a denied acquisition may trigger one re-decision, and a stopped run releases capacity. Assembly consumes the real generated `agents` list and never silently drops entries. Telemetry, security-audit, and CI event feeds expose only approved, sanitized data through the same registry and tenant boundary.
10. **Per-server catalog admission.** The catalog reader joins live registrations with current `mcp_server` components. A live registration without a component is an onboarding state, not tampering. The reader skips that server and logs one warning. `multiplexer_status` lists each skipped server under `unadmitted_servers`. Every other integrity fault stays fatal. These faults include bad receipts, changed components, unresolved pins and content mismatches. Duplicates and page-bound breaches also stay fatal.
11. **Fleet onboarding.** One idempotent pass onboards every enabled streamable-HTTP server in the MCP config. The pass registers the server in `__commons__`. It captures the served tools, prompts, skills and pack resources through the connector SDK. It attests that catalog with EG and imports the pack under the EG binding. A failure of one server leaves the other servers unaffected. The pass reports each failure by server name. The operator command `arbora-production-ops onboard-fleet` runs one full pass. Boot starts the same pass on a background thread. The boot thread never blocks serving and never stops it. A fresh store needs no manual step.
12. **Registration renewal.** A `RegisterServer` lease expires after its TTL. EG has no heartbeat operation. Each pass therefore re-registers every lease that expires within six hours. The pass covers fleet servers and the self-served `arbora` and `meristem` registrations. Each renewal window uses a new idempotency key. The boot thread repeats the pass every 30 minutes. After a pass admits a new server, the multiplexer re-reads the EG catalog. The multiplexer refuses that refresh while a child session runs. Then the next restart admits the server.

13. **OpenAPI operation schema preflight.** Before invoking an admitted OpenAPI operation alias, Arbora reads the SDK manifest and all ordered schema fragments. It uses the same authority-admitted child session for reads and invocation. SDK reconstruction must validate the canonical document and all hashes. Both reconstructed schemas must exactly match the admitted tool. The alias, operation and requested action must agree. Recheck caller delegation, runtime generation, catalog revision and tool mapping before every resource read and the final call. Missing, stale, incomplete, oversized or mismatched disclosure refuses before invocation. Do not automatically retry schema-bound aliases after uncertain outcomes. Schema preflight is read-only and does not replace existing MCP write confirmation or effect handling.

## Delivery slices and ownership

| Slice | IDs | Acceptance boundary |
|---|---|---|
| Registry and generated binding | ARBORA-FLEET-R011, ARBORA-FLEET-R012, ARBORA-FLEET-R016 | Exact engine coverage, stable digest, artifact drift checks |
| Intent and discovery | ARBORA-FLEET-R013, ARBORA-FLEET-R014, ARBORA-FLEET-R005, ARBORA-FLEET-R006, ARBORA-FLEET-R007 | Ten resident tools, typed schemas, no legacy harvest, FastMCP 4 protocol proof |
| Connector and fleet item inputs | ARBORA-FLEET-R001, ARBORA-FLEET-R002, ARBORA-FLEET-R003, ARBORA-FLEET-R004, ARBORA-FLEET-R008 | Real schema pins, pack annotations, typed write-back, sanitized feed metadata |
| Fleet invocation and safety | ARBORA-FLEET-R015, ARBORA-FLEET-R018, ARBORA-FLEET-R019, ARBORA-FLEET-R020, ARBORA-FLEET-R021, ARBORA-FLEET-R035 | Native load/call, exact scopes, policy, schema-bound child preflight, no bypass, parity |
| Orchestration correctness | ARBORA-FLEET-R009, ARBORA-FLEET-R010 | Atomic admission, correct generated assembly agents |
| Reload and acceptance | ARBORA-FLEET-R022, ARBORA-FLEET-R051, ARBORA-FLEET-R017 | Atomic generation swap, re-ingestion, negative cases, replica/served proof |
| Fleet onboarding | ARBORA-FLEET-R026, ARBORA-FLEET-R027, ARBORA-FLEET-R028, ARBORA-FLEET-R030 | Per-server admission, attested import of each child catalog, lease renewal, unapproved access mappings |

The engine owns its durable records and method contract. The connector SDK owns pack and connector certification. Arbora owns serving composition, registry projection, fleet policy, session loading, and reload. A contributor may replace a missing external service with the fixtures and local fake adapters described in [test-spec.md](test-spec.md).

## Acceptance and evidence

Acceptance requires every functional rule above, the positive/negative matrix in [test-spec.md](test-spec.md), a clean checkout run, generated artifact parity, no new duplication, and a served multi-session/multi-replica proof for reload and authority. Proof records must name the exact commit, command, fixture or endpoint, result, timestamp, and any environment limitation. Release-only probes may run after source lands. Acceptance still requires those probes to pass. The HTML spec report may render this table directly; Markdown remains authoritative.

| Slice | Evidence |
|---|---|
| Registry and generated binding | Pending exact revision and gate results |
| Intent and discovery | Pending exact revision and gate results |
| Connector and fleet item inputs | Pending exact revision and gate results |
| Fleet invocation and safety | Pending exact revision and gate results |
| Orchestration correctness | Pending exact revision and gate results |
| Reload and acceptance | Pending exact revision and gate results |
| Fleet onboarding | Branch `feat/fleet-onboarding`; `tests/fleet/test_fleet_onboarding.py`, `tests/test_fleet_catalog_reader.py` |

## Fixed design decisions

- `fleet.catalog.reload` is the public control ID and its request/result fields are specified above. Dry-run validates and reports a candidate without swapping the active pointer.
- Use the engine's generated durable event contract for catalog delta receipts and replay. Arbora supplies a local fixture adapter for contributor tests. Event keys include tenant, generation, sequence, and item ID to make replays idempotent.
- Arbora observes each child catalog over MCP, as the multiplexer does. EG issues the binding through `ConnectorPack.attest_self_served_catalog`. Arbora must be the bound importer of each fleet connector. The deployment binds it through `MEDULLA_CONNECTOR_PACK_IMPORTERS` or `ConnectorPack.bind`. Arbora never binds itself.
- Ship a local embedded policy and allow/deny fixtures in this repository so a fresh checkout exercises policy without a remote PDP.

Requirement IDs are defined in [requirements.md](requirements.md); delivery state per ID is in `status.json`.

## Certified fleet execution extension

R034 adds dependency-ordered certification and full workflow tool admission.
R024 adds typed provisioning and measured capacity with EG result aggregation.
R002 adds versioned nested definition admission; R027 joins discovery, distribution, provisioning and ingested skill consumption.
R019, R021 and R005 consume these contracts through their existing authority and work-item paths.
The served integration tests for these definitions have not been executed.
The design and producer dependencies are in [plan.md](plan.md); required positive and negative cases are in [test-spec.md](test-spec.md).


## Repository source-effect composition

R003.4 preserves the complete original writable-fleet acceptance, including generic connectors and restart/fault behavior.
R003.5 through R003.10 extend the same owner with an approved repository-effect profile.
All existing R003 children remain required; repository-only proof cannot replace original fleet-wide acceptance.

Arbora authenticates, binds trusted configuration, confirms, routes and projects evidence through its existing shared invoke pipeline.
The SDK and admitted connector own conditional provider mutation, immutable revisions, independent readback and source reconciliation.
EG retains canonical change sets, approval authority and durable receipts. Ingestion and prompt exports grant no write authority.
ARBORA-OPS-R009 remains a reference to existing authority requirements; this extension changes no approval or identity architecture.

The SDK producer definition merged at `0c6c53dd63fe2a8f9b2ac3568b6d0e8f2c602734`.
That definition does not establish an available production repository adapter or completed runtime acceptance.
The current Arbora preview helpers do not perform this served journey. The required acceptance cases have not run for this change.

## Additional owner requirements

- `ARBORA-FLEET-R024.10`: Owner scope and complete acceptance are defined in requirements.md.
- `ARBORA-FLEET-R024.11`: Owner scope and complete acceptance are defined in requirements.md.
- `ARBORA-FLEET-R002.9`: Owner scope and complete acceptance are defined in requirements.md.
- `ARBORA-FLEET-R034.13`: Owner scope and complete acceptance are defined in requirements.md.
- `ARBORA-FLEET-R034.14`: Owner scope and complete acceptance are defined in requirements.md.

## Pinned loads and full connector coverage

R059 lets a caller pin tools so they stay loaded across sessions and arbora restarts, through the `manage` intent tool. Pins are durable per principal, exempt from eviction and idle expiry, and capped separately.
R060 requires every connector in the org registry to be mounted and to serve tools in the catalog, and a served status check fails and names any that do not.
Both extend the session loading of R018 and the intent surface of R029. Neither adds a resident tool.

## User Scenarios & Testing

### User Story 1 - Keep my tools loaded (Priority: P1)

A caller pins the tools it uses every day. The tools stay loaded across sessions and arbora restarts without a repeat load.

**Acceptance Scenarios**:

1. **Given** a caller with 2 pinned tools and a full session, **When** it loads 70 more tools with eviction, **Then** both pinned tools stay loaded.
2. **Given** a restarted arbora, **When** the same caller starts a session, **Then** its pinned tools are loaded again under its current scopes.

### User Story 2 - See every connector in the catalog (Priority: P1)

An operator checks that every registered connector is multiplexed and serves tools.

**Acceptance Scenarios**:

1. **Given** a registered connector with no admitted tools, **When** the operator asks for a strict status, **Then** the call refuses and names that connector.

### User Story 3 - Share a planet that keeps its edits (Priority: P2)

The owner of a world shares it for a session. The players dig and build, and everything is there on the next visit. The owner stays in control of every larger change.

**Acceptance Scenarios**:

1. **Given** a world without a grant, **When** its session server sends a batch, **Then** the call refuses `PLANET_GRANT_REQUIRED`.
2. **Given** a confirmed grant, **When** the server sends batches for a session, **Then** each one is stored without a further preview and in one order.
3. **Given** an open grant, **When** the owner resets the world or a player uses a 40 m brush, **Then** that action has its own preview.
4. **Given** an open grant, **When** the owner ends it, **Then** the next batch refuses.

### Edge Cases

- A pin above the pinned cap of 32 refuses with `LOAD_CAP_EXCEEDED`.
- A pin whose scope was revoked stays stored, loads nothing and shows as suspended.
- A connector registered under a different server key reports missing until the registry maps it.
- Two session servers write to one world: the grant names one writer, and the engine refuses a stale sequence. Rows: `ARBORA-FLEET-R160.2`, `ARBORA-FLEET-R160.4`.
- The engine lacks the ordered append: the planet operations refuse and no write runs without the order check. Rows: `ARBORA-FLEET-R160.7`.
- The writer stops between copy and trim: readers see each entry once. Rows: `ARBORA-FLEET-R160.3`.
- The write target changes between the preview and the run: the run refuses (`ARBORA-FLEET-R150.2`).

## Requirements

- **FR-001**: A caller pins and unpins tools through `manage`, with durable per-principal storage and a separate cap. Rows: `ARBORA-FLEET-R059`.
- **FR-002**: Every registered connector is mounted and serves tools, and a served check names each one that does not. Rows: `ARBORA-FLEET-R060`.
- **FR-003**: A caller loads and unloads the tools of one connector group. Rows: `ARBORA-FLEET-R061`.
- **FR-004**: The fleet serves the city layout read from the engine world view, with no placement logic or second registry in arbora. Rows: `ARBORA-FLEET-R084`.
- **FR-005**: Arbora states which agents can use each fleet tool, which one acts, and which connector has a tool with no agent. Rows: `ARBORA-FLEET-R137`, `ARBORA-FLEET-R137.1`, `ARBORA-FLEET-R137.2`, `ARBORA-FLEET-R137.3`, `ARBORA-FLEET-R137.4`, `ARBORA-FLEET-R137.5`.
- **FR-006**: The door serves the list of core projects from the ecosystem catalog. Rows: `ARBORA-FLEET-R161`.
- **FR-007**: The door keeps the edits, snapshots and rights of a shared planet, under one confirmed grant for edits and one preview for every other action. Rows: `ARBORA-FLEET-R160.1`, `ARBORA-FLEET-R160.2`, `ARBORA-FLEET-R160.3`, `ARBORA-FLEET-R160.4`, `ARBORA-FLEET-R160.5`, `ARBORA-FLEET-R160.6`, `ARBORA-FLEET-R160.7`.
- **FR-008**: A connector write goes only to the system that the ontology names for its concept. Rows: `ARBORA-FLEET-R150`.
- **FR-009**: A caller uses a screen through the one door: one provider per host, evidence without screen content, and a stop that any operator can use. Rows: `ARBORA-FLEET-R140`, `ARBORA-FLEET-R140.8`, `ARBORA-FLEET-R140.9`, `ARBORA-FLEET-R140.10`.
- **FR-010**: Each agent run is told what this person has, what fits the request and what is remembered, before its first model request. Rows: `ARBORA-FLEET-R170`.
- **FR-011**: The connectors of an installation are seen and managed at every front end (rollup). Rows: `ARBORA-FLEET-R180`.
- **FR-012**: A person sees every connector with its version, its state and what it brings. Rows: `ARBORA-FLEET-R180.1`.
- **FR-013**: The life of a connector is one explicit state machine. Rows: `ARBORA-FLEET-R180.2`.
- **FR-014**: Install, configure, update, roll back, switch off and remove each need an approval. Rows: `ARBORA-FLEET-R180.3`.
- **FR-015**: A connector is installed the way of the environment arbora runs in. Rows: `ARBORA-FLEET-R180.4`.
- **FR-016**: The account that installs connectors reaches only the connectors' own space. Rows: `ARBORA-FLEET-R180.5`.

## Success Criteria

- **SC-001**: A pinned tool survives eviction, idle expiry and a restart in one served test. Rows: `ARBORA-FLEET-R059.9`.
- **SC-002**: A missing or empty connector fails the strict status in one served test. Rows: `ARBORA-FLEET-R060.5`.
- **SC-003**: For one onboarded connector, discovery, the graph and the census give the same agents for each tool. Rows: `ARBORA-FLEET-R137.6`.
- **SC-004**: No world change, no large brush and no edit outside the six confirmed facts runs without its own preview. Rows: `ARBORA-FLEET-R160.4`, `ARBORA-FLEET-R160.5`, `ARBORA-FLEET-R160.6`.
- **SC-005**: 4800 edits of a 60 s session come back in order after a restart, and an append of 256 entries has a p95 of at most 100 ms. Rows: `ARBORA-FLEET-R160.8`.
- **SC-006**: Two connectors that both serve a shopping list never hold two lists after any sequence of served writes. Rows: `ARBORA-FLEET-R150.6`.
- **SC-007**: 0 evidence entries, logs or errors hold the marker text of the test screen, and a stopped session takes no further call. Rows: `ARBORA-FLEET-R140.8`, `ARBORA-FLEET-R140.9`.
- **SC-008**: The brief and the look take a p95 of at most 300 ms before the first model request, and no unknown name reaches a connector. Rows: `ARBORA-FLEET-R170.4`, `ARBORA-FLEET-R170.12`.

## Assumptions

- The medulla store accepts a per-principal pin record kind. A medulla row must define it before the store row lands.
- The registry owner adds an `mcp_server` field to each connector entry whose server key differs from its repository name.
