# Implementation tasks

Check a task only after its linked code and tests land. A checked source task is not acceptance; the final release task records served evidence.

- T01 — Inventory existing fleet/MCP code and generated engine/SDK contracts; record current behavior and one owner per interface. Cover ARBORA-FLEET-R001, ARBORA-FLEET-R002, ARBORA-FLEET-R004, ARBORA-FLEET-R006, ARBORA-FLEET-R007.
- T02 — Define frozen `OpSpec`, stable IDs, exact scope/effect metadata, canonical digest, reviewed engine exclusions, and generator checks. Cover ARBORA-FLEET-R011, ARBORA-FLEET-R012, ARBORA-FLEET-R016.
- T03 — Implement typed `invoke` with caller validation, narrowing policy, service executor, effect plans, audit, and stable errors. Move child dispatch behind one fleet gateway. Cover ARBORA-FLEET-R015, ARBORA-FLEET-R021, ARBORA-FLEET-R003.
- T04 — Project the six intent verbs and four resident fleet tools, generated schemas/resources, cross-surface discovery, and bounded resolver. Remove obsolete harvest and granular registration in the same cutover. Cover ARBORA-FLEET-R013, ARBORA-FLEET-R014, ARBORA-FLEET-R005, ARBORA-FLEET-R006, ARBORA-FLEET-R007, ARBORA-FLEET-R020. ARBORA-FLEET-R006 is now a rollup over ARBORA-FLEET-R006.1-.5; ARBORA-FLEET-R007 is now a rollup over ARBORA-FLEET-R007.1-.3.
- **ARBORA-FLEET-R014.1:** `ask` does not route a plain question to an operation it cannot run. Evidence: `tests/api/test_resolve.py`.
- ARBORA-FLEET-R005.1 (child, producer): `arbora/a2a/work_items.py` (`WorkItemView`, `work_item_view`, `parse_work_item_view`, `list_work_item_views`) + `tests/a2a/test_work_items.py`.
- ARBORA-FLEET-R006.1 (child, producer): `tests/fleet/test_harvest_inventory.py` pins the current harvest call-site baseline in `arbora/fleet/multiplexer.py`.
- ARBORA-FLEET-R006.2 (child, consumer of .1): cut `_probe_skills`/`_probe_prompts` over to the resident `build_local_skill_catalog` path for an already-admitted child, keeping fallback for a non-admitted one.
- ARBORA-FLEET-R006.3 (rollup over .3.1-.3.4, consumer of .2): remove the harvest helpers in `arbora/fleet/multiplexer.py` once no caller remains.
- ARBORA-FLEET-R006.3.1 (child): route `_probe_protocol_families`'s two harvest calls through `_resolve_via_local_catalog_or_harvest`.
- ARBORA-FLEET-R006.3.2 (child, consumer of .3.1): delete the non-admitted fallback and `_harvest_resource_bodies` once every mounted child is catalog-admitted.
- ARBORA-FLEET-R006.3.3 (child, consumer of .3.2): delete `_harvest_deadline`, `_HARVEST_DEADLINE_SHARE`, `_harvest_error_reason`.
- ARBORA-FLEET-R006.3.4 (child, consumer of .3.3): delete `_SKILL_HARVEST_SPEC`, `_PROMPT_HARVEST_SPEC`.
- ARBORA-FLEET-R006.4 (child, consumer of .3): rename `_harvest_probe_results` to `_settled_probe_results` in `arbora/fleet/multiplexer.py`.
- ARBORA-FLEET-R006.5 (child, closing audit, consumer of .1-.4): `tests/fleet/test_no_harvest_remains.py` asserts the R006.1 baseline is now zero.
- ARBORA-FLEET-R007.1 (child, producer, cross-repo: scion-sdk): `scion_sdk/mcp/server.py`'s `create_mcp_server()` registers a native `.prompt()`/`.resource()`/`.resource_template()`.
- ARBORA-FLEET-R007.2 (child, consumer of .1, cross-repo: meristem): `arbora/mcp_server/backing/arbora_surface.py`'s `register_arbora_surface()` backing `FastMCP("arbora-backing")` registers native prompts/resources/templates.
- ARBORA-FLEET-R007.3 (child, consumer of .2, this repo): `arbora/mcp_server/server.py` serves the composed loop end to end + `tests/mcp/test_fastmcp4_native.py`.
- T05 — Build one filtered catalog for all six item kinds, native per-session mounts, cap/expiry/eviction, queued notifications, fallback calls, and credential delegation. Cover ARBORA-FLEET-R018, ARBORA-FLEET-R001, ARBORA-FLEET-R004.
- T06 — Install embedded/remote Eunomia policy in arbora. Prove exact scopes and principal rules at discover/load/call and fail-closed outage behavior. Cover ARBORA-FLEET-R019, ARBORA-FLEET-R021.
- T07 — Add atomic generation refresh, durable ordered delta receipts, last-known-good fallback, in-flight drain, replay, and replica convergence. Cover ARBORA-FLEET-R022 and ARBORA-FLEET-R051.
- T08 — Certify actual connector schemas and annotations; expose typed write-back and sanitized telemetry/security/CI feed metadata through registry ops. Cover ARBORA-FLEET-R002, ARBORA-FLEET-R003, ARBORA-FLEET-R008.
- T08 — Certify actual connector schemas and annotations; expose typed write-back and sanitized telemetry/security/CI feed metadata through registry ops. Cover ARBORA-FLEET-R002, ARBORA-FLEET-R003, ARBORA-FLEET-R008.
- T09 — Correct generated assembly agent parsing. Cover ARBORA-FLEET-R010. (ARBORA-FLEET-R009 split into T09.1-T09.3 below.)
- T09.1 (ARBORA-FLEET-R009.1): Build the typed capacity-acquisition primitive (ledger): all-or-nothing acquire, exactly one re-decision on denial, release on stop.
- T09.2 (ARBORA-FLEET-R009.2): Wire the capacity ledger into `arbora/a2a/routing.py`'s `acquire_capacity`.
- T09.3 (ARBORA-FLEET-R009.3): Wire the capacity ledger into `arbora/a2a/routing.py` and `composition.py`'s publish step.
- T08 — Certify actual connector schemas and annotations; expose typed write-back and sanitized telemetry/security/CI feed metadata through registry ops. Cover ARBORA-FLEET-R002, ARBORA-FLEET-R003, ARBORA-FLEET-R008. ARBORA-FLEET-R003 is now a rollup over ARBORA-FLEET-R003.1-.3.
- ARBORA-FLEET-R002.1 (child, producer): `arbora/fleet/catalog_items.py` (`compute_schema_fingerprint`, `CatalogItem.schema_fingerprint`, wired into `_probed_item`) + `tests/fleet/test_schema_fingerprint.py`.
- ARBORA-FLEET-R003.1 (child, producer): `arbora/api/ops/write_back.py` (`WriteBackPreviewRequest`, `WriteBackPreviewResult`, `preview_write_back`) + `tests/api/test_write_back_preview.py`.
- ARBORA-FLEET-R003.2 (child): bind the ARBORA-FLEET-R003.1 preview model into the operation registry as an `OpSpec` (`Confirm.PLAN`, `Idempotency.KEY_REQUIRED`), plus a restart/fault test.
- ARBORA-FLEET-R008.1 (child, producer): `arbora/fleet/feeds.py` (`FeedEvent`, `FeedEventRejected`, `rum_event`, `security_audit_event`, `cicd_event`) + `tests/fleet/test_feeds.py`.
- ARBORA-FLEET-R008.2 (child): wire real connector ingestion for each feed and pass events through `connector_items()`/`_pack_annotations()` into the registry/tenant-boundary check.
- T09 — Correct generated assembly agent parsing and all-or-nothing capacity admission, one re-decision, and release on stop. Cover ARBORA-FLEET-R009, ARBORA-FLEET-R010.
- ARBORA-FLEET-R009.1 (child): `arbora/a2a/routing.py` evaluates a candidate run against the current admission state.
- ARBORA-FLEET-R009.2 (child): `arbora/a2a/composition.py` commits an evaluated run together with its synthesis evidence.
- ARBORA-FLEET-R009.3 (retired): superseded by the engine-backed run admission.
- ARBORA-FLEET-R003.1 (child, producer): `arbora/api/ops/write_back.py` (`WriteBackPreviewParams`, `WriteBackCommitParams`, `WriteBackPreview`, `WriteBackReceipt`, `derive_write_back_idempotency_key`) + `tests/api/test_write_back_models.py`.
- ARBORA-FLEET-R003.2 (child, consumer of .1): register `fleet.write_back.preview`/`fleet.write_back.commit` as typed `OpSpec` entries in `arbora/api/ops/write_back.py`, wired into `arbora/api/ops/registry_factory.py` + `tests/api/test_write_back_ops.py`.
- ARBORA-FLEET-R003.3 (child, consumer of .2): restart/fault test `tests/fleet/test_write_back_restart.py` proving idempotent replay and preview gating survive a service restart.
- T09 — Correct generated assembly agent parsing and all-or-nothing capacity admission, one re-decision, and release on stop. Cover ARBORA-FLEET-R009, ARBORA-FLEET-R010.
- T09.1 — Capacity-acquisition primitive (acquire/release, one re-decision) in `arbora/control_plane/runs/capacity.py`. Cover ARBORA-FLEET-R009.1.
- T09.2 — Wire `arbora/a2a/routing.py`/`composition.py` evaluate/commit/publish through the ARBORA-FLEET-R009.1 primitive. Cover ARBORA-FLEET-R009.2.
- T10 — Run clean-checkout format/lint/types/tests, generated artifact and public-surface checks, CCCC, KISS, jscpd, dupehound, authority parity, and local served protocol matrix. Cover ARBORA-FLEET-R016, ARBORA-FLEET-R017.
- T11 — Land reviewed code and record merge commits per slice in `spec.md`; source evidence alone does not establish completed acceptance.
- T12 — Run the disposable two-replica reload and fault probe against the landed revision. Attach generation, receipt, trace, timing, and policy evidence. Record completed acceptance only for passing slices.
- T13 — Add or verify a check script that scans every fleet connector count-pin site (compatibility matrix, bundle-catalog schema, check scripts, `ontology.lock`, federated IRI, `genesis.yaml`) and fails when any site disagrees with the live connector count. Cover ARBORA-FLEET-R023, not covered by T01–T12.
- T14 (ARBORA-FLEET-R024): Take over fleet reconciliation, autoscaling, scaling authority and deploy watch from the agent runtime as typed Arbora operations with parity and authorization tests. Split into T14.1–T14.3 below; ARBORA-FLEET-R024 is now a rollup over ARBORA-FLEET-R024.1–R024.3.
- ARBORA-FLEET-R023.1 (child, producer): `arbora/fleet/connector_count_pins.py` + `scripts/check_connector_count_pins.py` + `tests/test_check_connector_count_pins.py`. Real sites (compatibility matrix, bundle-catalog schema, `ontology.lock`, federated IRI) remain cross-repo/Meristem-owned follow-up.
- T14 (ARBORA-FLEET-R024): Take over fleet reconciliation, autoscaling, scaling authority and deploy watch from the agent runtime as typed Arbora operations with parity and authorization tests.
- T14 (ARBORA-FLEET-R024): Take over fleet reconciliation, autoscaling, scaling authority and deploy watch from the agent runtime as typed Arbora operations with parity and authorization tests. Split into T14.1–T14.3 below; ARBORA-FLEET-R024 is now a rollup over ARBORA-FLEET-R024.1–R024.3.
- T14.1 (ARBORA-FLEET-R024.1): Port the deploy-watch verdict decision (`arbora.control_plane.fleet_watch.service`'s probe-reduction rule) as a typed `fleet.deploy_watch.evaluate` Arbora operation behind the shared registry caller/scope/policy chokepoint, with parity tests against the original success/failed/unobserved rule and a negative test refusing a caller without the `mcp:delegate` scope.
- T14.2 (ARBORA-FLEET-R024.2): Port the remaining fleet reconciler, autoscaler, scaling-authority and deploy-watch scheduling/rollback-dispatch behavior as typed Arbora operations, wired into the served operation registry, with parity and authorization tests matching T14.1's pattern.
- T14.3 (ARBORA-FLEET-R024.3): Cross-repo — remove the superseded reconciler/autoscaler/scaling-authority/deploy-watch modules from meristem's `orchestration/` package and redirect its agent runner and planning code to call the Arbora operations from T14.1–T14.2. Blocked on T14.2 landing; out of scope for this (arbora-only) lane.
- T19 (ARBORA-FLEET-R029): Serve the meristem intent contract, register A2A, browser and RLM as `act` operations, and remove the fleet meta-tools and visibility middleware. Merge together with meristem PR #54. (Landed via PR #51, merge commit `db8d44259c3da06c2b0a48b685ca87a01debaaca`; `arbora/mcp_server/server.py` calls `backing_server(mcp)` from `arbora.mcp_server.backing.arbora_surface`; no `SessionVisibilityMiddleware` class remains; `tests/mcp_server/test_graph_tool_surface.py` passes.)
- T20 (ARBORA-FLEET-R029): Remove `MCP_TOOL_MODE` from the fleet configuration: the MCP config files, deployment manifests, config generator and README environment tables.
- T21 (ARBORA-FLEET-R029): Retire `MCP_ALWAYS_LOAD` and `MCP_ALWAYS_LOAD_TOOLS` and the eager-mount path in `arbora/fleet/multiplexer.py`. A fleet call mounts what it needs.
- T22 (ARBORA-FLEET-R029): Rename the internal `find_tools`/`load_tools`/`unload_tools`/`multiplexer_status` methods and comments in `arbora/fleet/` and `arbora/api/ops/fleet.py` to the intent operation names.
- **ARBORA-FLEET-R029.1:** Refuse an empty unscoped `fleet.catalog.search` as `INVALID_ARGUMENT` (HTTP 400), not an internal error.
- **ARBORA-FLEET-R029.2:** Keep the served tool table exact for the intent router's fail-closed coverage gates: serve the start-up-registered RLM operation (`graph_rlm`) only as a backing-server `act` tool (build-time registration, engine client resolved on first use), never into the tool table or its routes, while it stays the declared external skill dependency outside the ToolSpec universe.
- **ARBORA-FLEET-R015.1:** Classify a failed `fleet.call` by the cause inside the task group. Log that cause. Keep a remote tracing-service child in the catalog without keys.
- **ARBORA-FLEET-R015.3:** Deny an unreadable policy ledger as `ledger_unreadable` with its cause, never as a spent rate budget.
- **ARBORA-FLEET-R015.5:** Refuse an allowed decision whose audit write failed with that cause, and log the failure at WARNING.
- T15 (ARBORA-FLEET-R026): Skip a registration without a component, log it, and report it in `multiplexer_status`.
- T16 (ARBORA-FLEET-R027): Add `arbora/fleet/onboarding.py`, the `onboard-fleet` command and the background boot pass.
- T17 (ARBORA-FLEET-R028): Renew fleet and self-served leases each pass with windowed idempotency keys; refresh the catalog after admission.
- T18 (ARBORA-FLEET-R027): Bind Arbora as the fleet importer in the deployment, roll out, and record the live `multiplexer_status` child count.
- T24 (ARBORA-FLEET-R027): Skip re-attest and re-import for an already-admitted server whose captured pack digest is unchanged; renew it instead of re-onboarding. Re-attesting unchanged content reused attest's digest-derived idempotency key under a freshly randomized request body, which EG refused as `IDEMPOTENCY_CONFLICT` on every pass after the first.
- T18 (ARBORA-FLEET-R030): Register each connector access contract as an unapproved virtual mapping during onboarding.
- T19 (ARBORA-FLEET-R030): Read ontology entries from the real pack archive accessor; confirm the duck-typed `entries` read against the SDK archive.
- T23 (ARBORA-FLEET-R030): Parse only ontology bodies that use the access-contract vocabulary. Log and skip a body the parser rejects.
- T20 (ARBORA-FLEET-R030): Bind each source to a live operation call and add an operator approval path.
- T24 (ARBORA-FLEET-R031): Add `MCPMultiplexer._catalog_tool_probe_info` reading tool descriptors off the installed EG catalog snapshot, and fall back to it in `discover_tools` only for a server whose live probe errored.

## MCPProjection reachability follow-up (2026-10-08, this lane)

Investigated whether `arbora/api/mcp/verbs.py`'s `MCPProjection` (R013) should
get a real caller outside `arbora/mcp_server/server.py`'s boot sequence, per
R012/R013's spec text. Finding: no, not as written. `arbora.mcp_server.backing.arbora_surface`
— the module PR #51 actually wired into the served bridge (`backing_server(mcp)`
in `server.py`) — imports only `arbora.mcp_server.backing._arbora_action_manifest`,
`intent_contract` and `tool_specs`. It does not import anything from
`arbora.api.*`. Confirmed with `grep -n "^from\|^import"` on
`arbora/mcp_server/backing/arbora_surface.py`.

That means the whole `arbora/api/registry/`, `arbora/api/invoke/` and
`arbora/api/mcp/` tree (R011, R012, R013, R014, R015, plus R007's
`arbora/api/mcp/resources.py` native `@mcp.resource(...)` registrations) has
no production caller and no architectural reason to gain one: the six-verb
surface it was built to serve is already shipped through a separate,
self-contained implementation. Wiring `MCPProjection` into any serving path
now would stand up a second, competing tool surface next to the one actually
in production — not a fix, a new problem. Recommend the orchestrator choose
one of:
- delete `arbora/api/registry/`, `arbora/api/invoke/`, `arbora/api/mcp/`
  and their tests (confirm no other reachable caller first), or
- mark R011/R012/R013/R014/R015 and R007's resource-registration clause
  `SUPERSEDED` by R029, the same disposition already due for R018/R020.

Also checked ARBORA-FLEET-R002's "empty placeholder" tool-schema fingerprint
language. The one hit, `policy.fingerprint_catalog(catalog)`
(`arbora/fleet/multiplexer.py:2918`), calls a method that
`_RUNTIME_CHILD_POLICY_METHODS` (same file, line 1093) requires any runtime
child policy to implement, but this is a *catalog*-level fingerprint on the
transport/spawn policy protocol, not the per-tool-pin schema fingerprint
R002 describes. Did not find where a per-tool-pin schema fingerprint is
computed or defaulted to empty; R002's concrete gap still needs locating
before it can be fixed.

## Spec-sweep audit notes (2026-10-08, this lane)

- ARBORA-FLEET-R026/R027/R028/R029/R030 have source on `origin/main` as of `7e3628a`: `arbora/fleet/onboarding.py` matches their descriptions line for line, `tests/fleet/test_fleet_onboarding.py` + `tests/fleet/test_fleet_access_contracts.py` + `tests/test_fleet_catalog_reader.py` + `tests/mcp_server/test_graph_tool_surface.py` all pass (33 tests) through the shared venv. The run used this worktree's checkout. Nothing further to do here.
- ARBORA-FLEET-R029's own spec text says it "supersedes the four resident tools in ARBORA-FLEET-R018 and ARBORA-FLEET-R020." PR #51 deleted the `SessionVisibilityMiddleware` class and the five fleet meta-tools. Review R018 and R020's old "replace the live multiplexer's own registered meta-tools" language. The replacement uses `arbora.mcp_server.backing.arbora_surface`. R018's `arbora/fleet/catalog_composition.py`/`multiplexer_ops.py` module still has no non-test caller.
- Flag for re-audit: `status.json` currently marks ARBORA-FLEET-R012/R013/R015 `LANDED`, but `MCPProjection` (`arbora/api/mcp/verbs.py`) is constructed only in `tests/api/test_mcp_verbs.py` — grep for a non-test importer finds none. The six-verb surface that actually ships is the separate `arbora.mcp_server.backing.arbora_surface` path from PR #51, not this `arbora/api/mcp/` package. Per the "landed means reachable" rule, this looks like a promotion based on merged-commit evidence alone, not reachability; the orchestrator should re-check before trusting these three as done, or confirm `arbora/api/mcp/` is deliberately superseded like R018/R020.
- Remaining items (R003, R011, R016, R017, R022) need composition into the served app's boot sequence or a design reconciliation. The `arbora/mcp_server/server.py` bootstrap block handles that composition, outside this lane's scope. Their recorded branch commits (`9a9b3f5c8e`, `3f5f354a36`, `fb06321fe1`, `1f3b30ff69`) conflict against current `main`. R022's conflict represents a behavioral regression. Its branch raises `FleetCatalogIntegrityError` on an unadmitted server. Main's R026 behavior skips that server and warns, so boot never fails. Porting that branch unchanged would restore the boot-failure mode R026 removed. This lane did not change those items.

Checked the remaining requirements (R004, R005, R006, R008, R009)
for existing partial code to extend instead of a fresh guess: none has one.
R004's capability/digest/modality/cost/latency fields do not exist anywhere
in `arbora/fleet/catalog_items.py`; R006's skill/prompt harvest removal
would cut deep into `arbora/fleet/multiplexer.py`'s probe-budget and
security-sensitive harvest machinery (not a small deletion); R009's capacity
admission has no code under `arbora/control_plane/runs/` or `arbora/a2a/`
beyond an unrelated audit-chain capacity check. None of these is a safe
10-minute slice without a real design decision first; none was attempted.

## Decomposition children (tracked)

- **ARBORA-FLEET-R002.2:** Remaining scope of ARBORA-FLEET-R002 (slice .2): Tool schema fingerprints recomputed from served schemas (rollup)
- **ARBORA-FLEET-R005.2:** Remaining scope of ARBORA-FLEET-R005 (slice .2): A2A task routing with typed work-item and lease operations (rollup)
- **ARBORA-FLEET-R009.2:** Routing and composition publish only through acquired capacity
- **ARBORA-FLEET-R008:** RUM, security-audit and CI/CD feeds join the catalog (rollup)

## Decomposition children (tracked)

- **ARBORA-FLEET-R051:** Catalog reload rejects invalid candidates, proves replica convergence
- **ARBORA-FLEET-R051.1:** Remaining scope of ARBORA-FLEET-R051 (slice .1): Catalog reload rejects invalid candidates, proves replica convergence
- **ARBORA-FLEET-R051.2:** Remaining scope of ARBORA-FLEET-R051 (slice .2): Catalog reload rejects invalid candidates, proves replica convergence
- **ARBORA-FLEET-R051.1:** Remaining scope of ARBORA-FLEET-R051 (slice .1): Catalog reload rejects invalid candidates, proves replica convergence (rollup)
- **ARBORA-FLEET-R051.2:** Remaining scope of ARBORA-FLEET-R051 (slice .2): Catalog reload rejects invalid candidates, proves replica convergence (rollup)
- **ARBORA-FLEET-R033:** Fleet-catalog `servers` read owned by arbora.
- **ARBORA-FLEET-R033.1:** Define the typed fleet-catalog `servers` reader.
- **ARBORA-FLEET-R033.2:** Add refusal tests for the `servers` reader.

## Certified fleet execution definitions

All tasks below remain unimplemented. The runtime integration tests have not run.

- **ARBORA-FLEET-R034.7:** Model: implement the requirement and bind its served acceptance test.
- **ARBORA-FLEET-R034.8:** Behavior: implement the requirement and bind its served acceptance test.
- **ARBORA-FLEET-R034.9:** Wiring: implement the requirement and bind its served acceptance test.
- **ARBORA-FLEET-R034.10:** Refusal: implement the requirement and bind its served acceptance test.
- **ARBORA-FLEET-R034.11:** Evidence: implement the requirement and bind its served acceptance test.
- **ARBORA-FLEET-R034.12:** Hot-path proof: implement the requirement and bind its served acceptance test.
- **ARBORA-FLEET-R024.4:** Model: implement the requirement and bind its served acceptance test.
- **ARBORA-FLEET-R024.5:** Behavior: implement the requirement and bind its served acceptance test.
- **ARBORA-FLEET-R024.6:** Wiring: implement the requirement and bind its served acceptance test.
- **ARBORA-FLEET-R024.7:** Refusal: implement the requirement and bind its served acceptance test.
- **ARBORA-FLEET-R024.8:** Evidence: implement the requirement and bind its served acceptance test.
- **ARBORA-FLEET-R024.9:** Hot-path proof: implement the requirement and bind its served acceptance test.
- **ARBORA-FLEET-R002.3:** Model: implement the requirement and bind its served acceptance test.
- **ARBORA-FLEET-R002.4:** Behavior: implement the requirement and bind its served acceptance test.
- **ARBORA-FLEET-R002.5:** Wiring: implement the requirement and bind its served acceptance test.
- **ARBORA-FLEET-R002.6:** Refusal: implement the requirement and bind its served acceptance test.
- **ARBORA-FLEET-R002.7:** Evidence: implement the requirement and bind its served acceptance test.
- **ARBORA-FLEET-R002.8:** Hot-path proof: implement the requirement and bind its served acceptance test.
- **ARBORA-FLEET-R027.1:** Model: implement the requirement and bind its served acceptance test.
- **ARBORA-FLEET-R027.2:** Behavior: implement the requirement and bind its served acceptance test.
- **ARBORA-FLEET-R027.3:** Wiring: implement the requirement and bind its served acceptance test.
- **ARBORA-FLEET-R027.4:** Refusal: implement the requirement and bind its served acceptance test.
- **ARBORA-FLEET-R027.5:** Evidence: implement the requirement and bind its served acceptance test.
- **ARBORA-FLEET-R027.6:** Hot-path proof: implement the requirement and bind its served acceptance test.
- **ARBORA-FLEET-R019.1:** Behavior: implement the requirement and bind its served acceptance test.
- **ARBORA-FLEET-R021.1:** Behavior: implement the requirement and bind its served acceptance test.
- **ARBORA-FLEET-R005.3:** Behavior: implement the requirement and bind its served acceptance test.

## Original scope residual acceptance

Historical parent evidence does not bind these new child IDs. Preserve the complete acceptance below before marking any child delivered.

- **ARBORA-FLEET-R019.2:** Original policy contract; bind and verify the complete acceptance cases.
- **ARBORA-FLEET-R021.2:** Original fleet authority contract; bind and verify the complete acceptance cases.
- **ARBORA-FLEET-R027.7:** Original fleet onboarding contract; bind and verify the complete acceptance cases.

## Repository source-effect composition units

- **ARBORA-FLEET-R003.4:** Implement original writable-fleet acceptance residual and bind the served acceptance defined in test-spec.md.
- **ARBORA-FLEET-R003.5:** Implement complete repository request binding and bind the served acceptance defined in test-spec.md.
- **ARBORA-FLEET-R003.6:** Implement trusted composition through shared invoke and bind the served acceptance defined in test-spec.md.
- **ARBORA-FLEET-R003.7:** Implement preview and approval bind the commit operation and bind the served acceptance defined in test-spec.md.
- **ARBORA-FLEET-R003.8:** Implement served effect and independent readback evidence and bind the served acceptance defined in test-spec.md.
- **ARBORA-FLEET-R003.9:** Implement zero-effect refusal parity and bind the served acceptance defined in test-spec.md.
- **ARBORA-FLEET-R003.10:** Implement durable replay across host and connector restart and bind the served acceptance defined in test-spec.md.

Preserve all existing R003 tasks and receipts. These added runtime cases have not run for this definition change.


## OpenAPI operation schema preflight

- [ ] T001 ARBORA-FLEET-R035 Bind schema-bound OpenAPI operation aliases to the admitted manifest and complete ordered SDK reconstruction on the invocation session. Compare both input/output schemas and action. Recheck authority/generation for every read and call. Disable uncertain-write replay, update the MCP dependency floor/lock, and record focused-vs-live evidence.

## Additional owner requirements

- [ ] T002 ARBORA-FLEET-R024.10 Deliver every requirement in requirements.md.
- [ ] T003 ARBORA-FLEET-R024.11 Deliver every requirement in requirements.md.
- [ ] T004 ARBORA-FLEET-R002.9 Deliver every requirement in requirements.md.
- [ ] T622 ARBORA-FLEET-R002.10 An entry without its own version takes the version of its release.
- [ ] T005 ARBORA-FLEET-R034.13 Deliver every requirement in requirements.md.
- [ ] T006 ARBORA-FLEET-R034.14 Deliver every requirement in requirements.md.

- **ARBORA-FLEET-R036 (rollup):** The connector contract is established on first connect (rollup).
- **ARBORA-FLEET-R036.1 (Model):** Add the typed model.
- **ARBORA-FLEET-R036.2 (Behavior):** Implement the behavior.
- **ARBORA-FLEET-R036.3 (Wiring):** Wire the production call site.
- **ARBORA-FLEET-R036.4 (Refusal):** Add the typed refusals.
- **ARBORA-FLEET-R036.5 (Evidence):** Emit the evidence.
- **ARBORA-FLEET-R036.6 (Hot-path proof):** Add the served hot-path test.
- **ARBORA-FLEET-R037 (rollup):** Tools load per job from the engine answer (rollup).
- **ARBORA-FLEET-R037.1 (Model):** Add the typed model.
- **ARBORA-FLEET-R037.2 (Behavior):** Implement the behavior.
- **ARBORA-FLEET-R037.3 (Wiring):** Wire the production call site.
- **ARBORA-FLEET-R037.4 (Refusal):** Add the typed refusals.
- **ARBORA-FLEET-R037.5 (Evidence):** Emit the evidence.
- **ARBORA-FLEET-R037.6 (Hot-path proof):** Add the served hot-path test.
- **ARBORA-FLEET-R038:** One protocol stack with one implementation per role.
- [x] T007 ARBORA-FLEET-R027.8 — `onboard-fleet --allow-mass-withdrawal` passes the operator's decision to the pack import.

- **ARBORA-FLEET-R041:** Registering a connector imports its full pack with no manual step (rollup).
- **ARBORA-FLEET-R041.1:** Model.
- **ARBORA-FLEET-R041.2:** Behavior.
- **ARBORA-FLEET-R041.3:** Wiring.
- **ARBORA-FLEET-R041.4:** Refusal.
- **ARBORA-FLEET-R041.5:** Evidence.
- **ARBORA-FLEET-R041.6:** Hot-path proof.
- **ARBORA-FLEET-R041.7:** Handshake trigger: start one `onboard` pass when the multiplexer completes the handshake.
- **ARBORA-FLEET-R041.8:** Reconnect compare: re-capture only on a changed `serverInfo` version or manifest digest; renew otherwise.
- **ARBORA-FLEET-R041.9:** Serving never blocks: log, report in the surface report, retry with backoff. Evidence: `tests/fleet/test_handshake_onboard.py::test_failed_capture_serves_tools_reports_gap_and_retries_with_backoff`.
- **ARBORA-FLEET-R041.10:** Rules unchanged: keep mass-withdrawal approval; keep `onboard-fleet` as manual or bulk re-sync.
- **ARBORA-FLEET-R015.2:** Answer a connector's destructive confirmation from a consumed plan; decline everything else.
- **ARBORA-FLEET-R041.15:** Read captured pack bodies from the SDK 0.5 archive section.
- **ARBORA-FLEET-R041.16:** Serve connector pack status as a read (`fleet.packs.status`).
- **ARBORA-FLEET-R041.17:** Write the agent-library catalog nodes into EG on each onboarding pass.
- **ARBORA-FLEET-R041.18:** Run the off-loop onboarding passes under the temporary client scope.
- **ARBORA-FLEET-R042:** arbora registers connector data resources as virtual-graph sources by policy (rollup).
- **ARBORA-FLEET-R042.1:** Model.
- **ARBORA-FLEET-R042.2:** Behavior.
- **ARBORA-FLEET-R042.3:** Wiring.
- **ARBORA-FLEET-R042.4:** Refusal.
- **ARBORA-FLEET-R042.5:** Evidence.
- **ARBORA-FLEET-R042.6:** Hot-path proof.
- **ARBORA-FLEET-R043:** arbora serves virtual-graph queries over connector data through the one door (rollup).
- **ARBORA-FLEET-R043.1:** Model.
- **ARBORA-FLEET-R043.2:** Behavior.
- **ARBORA-FLEET-R043.3:** Wiring.
- **ARBORA-FLEET-R043.4:** Refusal.
- **ARBORA-FLEET-R043.5:** Evidence.
- **ARBORA-FLEET-R043.6:** Hot-path proof.
- **ARBORA-FLEET-R043.7:** Source executor. Evidence: `tests/fleet/test_source_executor.py`.
- **ARBORA-FLEET-R044:** dev4 content surface.
- **ARBORA-FLEET-R044.1:** dev4 content surface.
- **ARBORA-FLEET-R044.2:** dev4 content surface.
- **ARBORA-FLEET-R044.3:** dev4 content surface.
- **ARBORA-FLEET-R044.4:** dev4 content surface.
- **ARBORA-FLEET-R044.5:** dev4 content surface.

### R015/R029 WebUI bridge integration evidence

The WebUI bridge is configured by the host and discovered through the existing preloaded `find` tool. Browser API support and active per-session registrations are separate facts. No preload grants identity, attended consent, execution permission or a browser session. Boot, discovery, owner isolation and teardown regression checks are required; full web-agent execution acceptance remains open.

- Qualify R015/R029 live agent-to-attended-browser proposals end to end, including exact session, human acceptance, native run cancellation and existing mutation confirmation.

## Medulla companion rows (2026-10-28)

- [ ] T008 ARBORA-FLEET-R052 Deliver the requirement in requirements.md.
- [ ] T009 ARBORA-FLEET-R052.1 Deliver the requirement in requirements.md.
- [ ] T010 ARBORA-FLEET-R052.2 Deliver the requirement in requirements.md.
- [ ] T011 ARBORA-FLEET-R052.3 Deliver the requirement in requirements.md.
- [ ] T012 ARBORA-FLEET-R052.4 Deliver the requirement in requirements.md.
- [ ] T013 ARBORA-FLEET-R052.4.1 Deliver the requirement in requirements.md.
- [ ] T014 ARBORA-FLEET-R052.4.2 Deliver the requirement in requirements.md.
- [ ] T015 ARBORA-FLEET-R052.4.3 Deliver the requirement in requirements.md.
- [ ] T016 ARBORA-FLEET-R052.4.4 Deliver the requirement in requirements.md.
- [ ] T017 ARBORA-FLEET-R052.4.5 Deliver the requirement in requirements.md.
- [ ] T018 ARBORA-FLEET-R052.4.6 Deliver the requirement in requirements.md.
- [ ] T019 ARBORA-FLEET-R053 Deliver the requirement in requirements.md.
- [ ] T020 ARBORA-FLEET-R045 Deliver the requirement in requirements.md.
- [ ] T021 ARBORA-FLEET-R034.15 Deliver the requirement in requirements.md.
- [ ] T022 ARBORA-FLEET-R001 Typed pack publisher replaces placeholder ContentPack.
- [ ] T023 ARBORA-FLEET-R002 Tool schema fingerprints recomputed from served schemas (rollup).
- [ ] T024 ARBORA-FLEET-R002.1 Per-tool schema fingerprint computed from the served schema.
- [x] T025 ARBORA-FLEET-R003 D18 write-back exposed only as a typed, previewed operation (rollup).
- [ ] T026 ARBORA-FLEET-R003.1 Typed write-back preview model and its refusal rule.
- [x] T027 ARBORA-FLEET-R003.2 Write-back registered as a typed, gated registry operation, not a native child tool.
- [ ] T028 ARBORA-FLEET-R004 Pack annotations carry capability, digest, modality, cost, latency.
- [ ] T029 ARBORA-FLEET-R005 A2A task routing with typed work-item and lease operations (rollup).
- [ ] T030 ARBORA-FLEET-R005.1 Typed WorkItem view, the GetWorkItem/ListWorkItems producer.
- [x] T031 ARBORA-FLEET-R006 Multiplexer skill and prompt harvest path removed.
- [ ] T032 ARBORA-FLEET-R007 Bridge runs on FastMCP 4 with native primitives (rollup).
- [ ] T033 ARBORA-FLEET-R008 RUM, security-audit and CI/CD feeds join the catalog (rollup).
- [x] T034 ARBORA-FLEET-R008.1 Typed feed-event model per feed kind.
- [ ] T035 ARBORA-FLEET-R008.2 Live feed ingestion wired into the catalog.
- [ ] T036 ARBORA-FLEET-R009 Run admission evaluates, commits and publishes with capacity control.
- [ ] T037 ARBORA-FLEET-R009.1 Capacity acquisition is all-or-nothing with one re-decision.
- [ ] T038 ARBORA-FLEET-R009.2 Routing and composition publish only through acquired capacity.
- [x] T040 ARBORA-FLEET-R003.3 Write-back idempotency and preview gating survive a service restart.
- [x] T041 ARBORA-FLEET-R006.1 Harvest call-site inventory, the removal baseline.
- [x] T042 ARBORA-FLEET-R006.2 Skill/prompt body-harvest cutover for an already-admitted child.
- [x] T043 ARBORA-FLEET-R006.3 Dead harvest helpers removed (rollup over `.3.1` to `.3.4`).
- [x] T044 ARBORA-FLEET-R006.3.1 Deliver `_probe_protocol_families` harvest calls routed through the cutover helper.
- [x] T045 ARBORA-FLEET-R006.3.2 Non-admitted fallback and `_harvest_resource_bodies` deleted.
- [x] T046 ARBORA-FLEET-R006.3.3 Deadline and error-reason helpers deleted.
- [x] T047 ARBORA-FLEET-R006.3.4 Harvest specs deleted.
- [x] T048 ARBORA-FLEET-R006.4 Residual harvest-named symbol renamed off the removed path.
- [x] T049 ARBORA-FLEET-R006.5 Closing audit: no harvest or hydration code remains.
- [x] T050 ARBORA-FLEET-R007.1 RETIRED: owned by scion-sdk.
- [x] T051 ARBORA-FLEET-R007.2 The arbora bridge surface registers native prompts, resources and resource templates.
- [ ] T052 ARBORA-FLEET-R007.3 The served bridge exercises native prompts, resources and templates end to end.
- [ ] T053 ARBORA-FLEET-R011 Registry core computes a canonical digest and authorized find.
- [ ] T054 ARBORA-FLEET-R012 Medulla-direct binding generator with reviewed exclusions.
- [ ] T055 ARBORA-FLEET-R012.1 Engine operations come from the engine's run-time method catalog, not a contract file.
- [x] T282 ARBORA-FLEET-R012.2 Offer no operation whose engine scope is pending.
- [ ] T056 ARBORA-FLEET-R013 MCP projection exposes the six verbs with typed schemas.
- [ ] T057 ARBORA-FLEET-R014 Resolver ranks catalog items with partitioned feedback.
- [ ] T058 ARBORA-FLEET-R014.1 Deliver `ask` does not route a plain question to an op it cannot run.
- [ ] T059 ARBORA-FLEET-R014.2 A request verb is not evidence for an op.
- [ ] T060 ARBORA-FLEET-R014.3 A plain question goes to the engine planner unless an op names it.
- [ ] T061 ARBORA-FLEET-R015 Typed operations cover agents, browser and fleet calls.
- [ ] T062 ARBORA-FLEET-R015.1 Arbora classifies a failed `fleet.call` by its real cause.
- [ ] T063 ARBORA-FLEET-R015.2 A plan-confirmed destructive relay answers the connector's confirmation.
- [ ] T064 ARBORA-FLEET-R015.3 An unreadable policy ledger is denied with its cause, not as a spent budget.
- [ ] T065 ARBORA-FLEET-R016 Automated gates catch API surface and compatibility drift.
- [ ] T066 ARBORA-FLEET-R017 Authority-parity oracle validates principal, operation and surface.
- [ ] T067 ARBORA-FLEET-R018 Multiplexer exposes four resident fleet tools over one catalog.
- [ ] T068 ARBORA-FLEET-R019 Eunomia narrows authority at discover, load and call.
- [ ] T069 ARBORA-FLEET-R021 Fleet capability checks require exact scopes and deny unknown tools.
- [x] T9530 [US1] ARBORA-FLEET-R021.3 Rule: the rights of a caller are decided once, at the door.
- [x] T9531 [US1] ARBORA-FLEET-R021.4 Rule: a shared connection belongs to nobody.
- [x] T9532 [US1] ARBORA-FLEET-R021.5 Rule: a list that a connector made for one person stays with that person.
- [ ] T070 ARBORA-FLEET-R022 Catalog reconciliation re-ingests via durable replay.
- [ ] T071 ARBORA-FLEET-R051 Catalog reload rejects invalid candidates, proves replica convergence (rollup).
- [ ] T072 ARBORA-FLEET-R023 Connector count pins stay consistent across the fleet.
- [x] T073 ARBORA-FLEET-R023.1 Pure connector count-pin comparison (producer).
- [ ] T074 ARBORA-FLEET-R024 Fleet reconciliation, scaling and deploy watch are served by arbora (rollup).
- [x] T075 ARBORA-FLEET-R051.1 Catalog reload rejects invalid candidates.
- [ ] T076 ARBORA-FLEET-R051.2 Multi-replica convergence is observed by generation and digest.
- [ ] T077 ARBORA-FLEET-R024.1 Deploy-watch verdict is a typed Arbora operation.
- [ ] T078 ARBORA-FLEET-R024.2 Reconcile, scale and deploy-watch dispatch are served operations.
- [ ] T079 ARBORA-FLEET-R024.750 Fail-closed fleet health evidence.
- [ ] T080 ARBORA-FLEET-R025 Skills from every installed package, and an always-offered core pack, join the find/load path.
- [ ] T081 ARBORA-FLEET-R029 The intent tools are the only MCP surface.
- [ ] T082 ARBORA-FLEET-R029.1 Catalog search refuses an empty unscoped request.
- [ ] T083 ARBORA-FLEET-R026 The catalog admits each server on its own.
- [ ] T084 ARBORA-FLEET-R026.1 Catalog scale bound.
- [ ] T085 ARBORA-FLEET-R026.2 Fleet catalog reads run under the process authority.
- [ ] T086 ARBORA-FLEET-R027 Arbora onboards every configured fleet server.
- [ ] T087 ARBORA-FLEET-R028 Arbora renews every registration before its lease lapses.
- [ ] T088 ARBORA-FLEET-R030 Fleet onboarding registers connector access contracts unapproved.
- [ ] T089 ARBORA-FLEET-R031 Deliver `find` ranks catalog-admitted tools when a live probe cannot answer.
- [ ] T090 ARBORA-FLEET-R032 Gateway widget fetches run under a bound service actor.
- [ ] T091 ARBORA-FLEET-R033 Fleet-catalog `servers` read owned by arbora (rollup).
- [ ] T092 ARBORA-FLEET-R033.1 Define the typed fleet-catalog `servers` reader.
- [ ] T093 ARBORA-FLEET-R033.2 Refusals of the `servers` reader.
- [ ] T094 ARBORA-FLEET-R034 Skills and workflows are admitted before they run (rollup).
- [ ] T095 ARBORA-FLEET-R034.1 Model.
- [ ] T096 ARBORA-FLEET-R034.2 Behavior.
- [ ] T097 ARBORA-FLEET-R034.3 Wiring.
- [ ] T098 ARBORA-FLEET-R034.4 Refusal.
- [ ] T099 ARBORA-FLEET-R034.5 Evidence.
- [ ] T100 ARBORA-FLEET-R034.6 Hot-path proof.
- [ ] T101 ARBORA-FLEET-R034.7 Model.
- [ ] T102 ARBORA-FLEET-R034.8 Behavior.
- [ ] T103 ARBORA-FLEET-R034.9 Wiring.
- [ ] T104 ARBORA-FLEET-R034.10 Refusal.
- [ ] T105 ARBORA-FLEET-R034.11 Evidence.
- [ ] T106 ARBORA-FLEET-R034.12 Hot-path proof.
- [ ] T107 ARBORA-FLEET-R024.4 Model.
- [ ] T108 ARBORA-FLEET-R024.5 Behavior.
- [ ] T109 ARBORA-FLEET-R024.6 Wiring.
- [ ] T110 ARBORA-FLEET-R024.7 Refusal.
- [ ] T111 ARBORA-FLEET-R024.8 Evidence.
- [ ] T112 ARBORA-FLEET-R024.9 Hot-path proof.
- [ ] T113 ARBORA-FLEET-R002.3 Model.
- [ ] T114 ARBORA-FLEET-R002.4 Behavior.
- [ ] T115 ARBORA-FLEET-R002.5 Wiring.
- [ ] T116 ARBORA-FLEET-R002.6 Refusal.
- [ ] T117 ARBORA-FLEET-R002.7 Evidence.
- [ ] T118 ARBORA-FLEET-R002.8 Hot-path proof.
- [ ] T119 ARBORA-FLEET-R027.1 Model.
- [ ] T120 ARBORA-FLEET-R027.2 Behavior.
- [ ] T121 ARBORA-FLEET-R027.3 Wiring.
- [ ] T122 ARBORA-FLEET-R027.4 Refusal.
- [ ] T123 ARBORA-FLEET-R027.5 Evidence.
- [ ] T124 ARBORA-FLEET-R027.6 Hot-path proof.
- [ ] T125 ARBORA-FLEET-R019.1 Workflow admission applies the same narrowing boundary.
- [ ] T126 ARBORA-FLEET-R021.1 Every workflow tool requires its declaration and grant binding.
- [ ] T127 ARBORA-FLEET-R005.3 Integrated work-item distribution and provisioning use the R027 flow.
- [ ] T128 ARBORA-FLEET-R027.9 Production CLI report stream.
- [ ] T9110 [US1] ARBORA-FLEET-R027.10 An unchanged catalog renews a stale reconciliation receipt on start. Bound to tests/fleet/test_stale_receipt_renewal.py. Size: S, 1 PR, 2 hours.
- [ ] T9111 [US1] ARBORA-FLEET-R027.11 A restart past the receipt age renews the receipt before the first publication.
- [x] T129 ARBORA-FLEET-R003.5 Complete repository request binding.
- [x] T130 ARBORA-FLEET-R003.6 Trusted composition through shared invoke.
- [x] T131 ARBORA-FLEET-R003.7 Preview and approval bind the commit operation.
- [x] T132 ARBORA-FLEET-R003.8 Served effect and independent readback evidence.
- [x] T133 ARBORA-FLEET-R003.9 Zero-effect refusal parity.
- [x] T134 ARBORA-FLEET-R003.10 Durable replay across host and connector restart.
- [ ] T135 ARBORA-FLEET-R036 The connector contract is established on first connect (rollup).
- [ ] T136 ARBORA-FLEET-R036.1 Model.
- [ ] T137 ARBORA-FLEET-R036.2 Behavior.
- [ ] T138 ARBORA-FLEET-R036.3 Wiring.
- [ ] T139 ARBORA-FLEET-R036.4 Refusal.
- [ ] T140 ARBORA-FLEET-R036.5 Evidence.
- [ ] T141 ARBORA-FLEET-R036.6 Hot-path proof.
- [ ] T142 ARBORA-FLEET-R037 Tools load per job from the engine answer (rollup).
- [ ] T143 ARBORA-FLEET-R037.1 Model.
- [ ] T144 ARBORA-FLEET-R037.2 Behavior.
- [ ] T145 ARBORA-FLEET-R037.3 Wiring.
- [ ] T146 ARBORA-FLEET-R037.4 Refusal.
- [ ] T147 ARBORA-FLEET-R037.5 Evidence.
- [ ] T148 ARBORA-FLEET-R037.6 Hot-path proof.
- [ ] T149 ARBORA-FLEET-R038 One protocol stack with one implementation per role.
- [ ] T150 ARBORA-FLEET-R039 Domain pack reads compose engine methods (rollup).
- [ ] T151 ARBORA-FLEET-R039.1 Model.
- [ ] T152 ARBORA-FLEET-R039.2 Behavior.
- [ ] T153 ARBORA-FLEET-R039.3 Wiring.
- [ ] T154 ARBORA-FLEET-R039.4 Refusal.
- [ ] T155 ARBORA-FLEET-R039.5 Evidence.
- [ ] T156 ARBORA-FLEET-R039.6 Hot-path proof.
- [ ] T157 ARBORA-FLEET-R040 arbora serves and reports the prompts, skills and resources of each connector.
- [ ] T9486 ARBORA-FLEET-R040.5 A prompt and a resource keep the rules of a call. Size: S, 1 PR, 2 hours.
- [ ] T158 ARBORA-FLEET-R040.1 The served gateway forwards the relay ops.
- [ ] T159 ARBORA-FLEET-R040.2 A relay read survives a child restart.
- [ ] T270 ARBORA-FLEET-R040.3 One paged fleet census, and the per-server read agrees with it.
- [ ] T160 ARBORA-FLEET-R041 Registering a connector imports its full pack with no manual step (rollup).
- [ ] T161 ARBORA-FLEET-R041.1 Model.
- [ ] T162 ARBORA-FLEET-R041.2 Behavior.
- [ ] T163 ARBORA-FLEET-R041.3 Wiring.
- [ ] T164 ARBORA-FLEET-R041.4 Refusal.
- [ ] T165 ARBORA-FLEET-R041.5 Evidence.
- [ ] T166 ARBORA-FLEET-R041.6 Hot-path proof.
- [ ] T167 ARBORA-FLEET-R041.7 Handshake trigger.
- [ ] T168 ARBORA-FLEET-R041.8 Reconnect compare.
- [ ] T169 ARBORA-FLEET-R041.9 Serving never blocks.
- [ ] T170 ARBORA-FLEET-R041.10 Rules unchanged.
- [ ] T171 ARBORA-FLEET-R041.11 A connector's declaration is captured as a pack resource.
- [ ] T172 ARBORA-FLEET-R041.12 The pack capture stays under the connector rate limit.
- [ ] T173 ARBORA-FLEET-R041.13 Mappings come from the captured declaration only.
- [ ] T174 ARBORA-FLEET-R041.14 Onboarding follows discovery and list changes.
- [ ] T175 ARBORA-FLEET-R041.15 Captured pack bodies are read from the archive section.
- [ ] T176 ARBORA-FLEET-R041.16 Connector pack status is a served read.
- [ ] T623 ARBORA-FLEET-R041.16.1 A stored pack that the engine cannot decode is imported again.
- [ ] T177 ARBORA-FLEET-R041.17 Onboarding writes the agent-library catalog into EG.
- [ ] T178 ARBORA-FLEET-R041.18 Off-loop passes own temporary EG transports.
- [ ] T179 ARBORA-FLEET-R041.19 A committed import with a failed projection is reported with its cause.
- [ ] T180 ARBORA-FLEET-R041.20 A long onboarding pass renews its graph authority between imports.
- [ ] T181 ARBORA-FLEET-R041.21 The catalog attest key covers the published component state.
- [ ] T182 ARBORA-FLEET-R042 arbora registers connector data resources as virtual-graph sources by policy (rollup).
- [x] T183 ARBORA-FLEET-R042.1 Model.
- [x] T184 ARBORA-FLEET-R042.2 Behavior.
- [x] T185 ARBORA-FLEET-R042.3 Wiring.
- [x] T186 ARBORA-FLEET-R042.4 Refusal.
- [x] T187 ARBORA-FLEET-R042.5 Evidence.
- [ ] T188 ARBORA-FLEET-R042.6 Hot-path proof.
- [ ] T189 ARBORA-FLEET-R043 arbora serves virtual-graph queries over connector data through the one door (rollup).
- [ ] T190 ARBORA-FLEET-R043.1 Model.
- [ ] T191 ARBORA-FLEET-R043.2 Behavior.
- [ ] T192 ARBORA-FLEET-R043.3 Wiring.
- [ ] T193 ARBORA-FLEET-R043.4 Refusal.
- [ ] T194 ARBORA-FLEET-R043.5 Evidence.
- [ ] T195 ARBORA-FLEET-R043.6 Hot-path proof.
- [ ] T196 ARBORA-FLEET-R043.7 Source executor.
- [ ] T197 ARBORA-FLEET-R044 arbora serves all installed content as native MCP primitives, declared the same as every connector (rollup).
- [ ] T198 ARBORA-FLEET-R044.1 Skills as `skill://`.
- [ ] T199 ARBORA-FLEET-R044.2 Prompts as fastmcp prompts.
- [ ] T200 ARBORA-FLEET-R044.3 Engine core ontology.
- [ ] T201 ARBORA-FLEET-R044.4 arbora's own prompts.
- [ ] T202 ARBORA-FLEET-R044.5 Package content onboards like connector content.
- [x] T203 ARBORA-FLEET-R041.17.1 RETIRED: the engine derives them from the pack.
- [ ] T9113 ARBORA-FLEET-R041.17.2 A connector with a refused statement is not onboarded.
- [ ] T9114 ARBORA-FLEET-R041.17.3 A source without a single class is named.
- [x] T9490 ARBORA-FLEET-R041.29 The statement names the tools in which server and pack differ.
- [x] T9491 ARBORA-FLEET-R041.30 The first handshake brings the finished pack along.
- [x] T9498 ARBORA-FLEET-R041.31 What follows from the bytes of a pack is derived in one pure call.
- [x] T9642 ARBORA-FLEET-R041.17.12 Only arbora's process states a pack. Bound to tests/test_real_boot_catalog_writer.py and tests/test_real_boot_catalog_writer_local.py. Size: S.
- [x] T9643 ARBORA-FLEET-R041.2.1 A connector that a person registers is read at once. Bound to tests/fleet/test_handshake_onboard.py::test_a_registered_connector_is_read_without_a_handshake. Size: S.
- [x] T9647 ARBORA-FLEET-R041.2.2 A release is proven only for the address it was read at. Bound to tests/fleet/test_moved_while_read.py. Size: S.
- [x] T9645 ARBORA-FLEET-R077.1 A `confirm` argument of the caller approves nothing. Bound to tests/fleet/test_confirm_argument.py. Size: S.
- [x] T9648 ARBORA-FLEET-R077.2 A call that goes past `fleet.call` never does what a person decides. Bound to tests/fleet/test_unasked_call.py. Size: S.
- [x] T9649 ARBORA-FLEET-R101.57 Each outward connection goes to the address that was judged. Bound to tests/fleet/test_address_at_registration.py and tests/fleet/test_outward_addresses.py. Size: M.
- [x] T9497 ARBORA-FLEET-R041.17.11 A connector counts as served only when a read of the catalog held it.
- [ ] T9290 ARBORA-FLEET-R041.17.10 Keep the engine's refusal with the digest of the refused content.
- [ ] T9291 ARBORA-FLEET-R051.3 Judge damaged catalog records per connector and per tool.
- [ ] T9292 ARBORA-FLEET-R051.4 Write a damaged record again from the proven release.
  - Release: the first arbora release that runs on medulla 3.3.7.
- [ ] T204 ARBORA-FLEET-R051.2.1 Convergence status is a served read.
- [ ] T205 ARBORA-FLEET-R052.5 Serve the cross-source questions through the intent surface.
- [x] T206 ARBORA-FLEET-R054 Onboarding sends the seed as SeedPart entries of the pack.
- [ ] T207 ARBORA-FLEET-R055 Serve the composed execution answer through the intent surface.
- [x] T9724 [US1] ARBORA-FLEET-R055.1 A question how something can be done gives the plan and starts nothing. Bound to tests/mcp_server/test_how_question.py::test_a_plain_question_shows_the_plan_and_starts_nothing. Size: S, 1 PR, 6 hours.
- [ ] T208 ARBORA-FLEET-R056 Intent surface answers the job, downtime and plan questions.
- [ ] T209 ARBORA-FLEET-R057 Source executor relays read-time access checks.
- [ ] T210 ARBORA-FLEET-R058 Host bootstrap declares data-prep fields to the engine.
- [x] T211 ARBORA-FLEET-R059.1 Add the PinRecord model, the PinStore protocol and the pinned cap knob.
- [x] T212 ARBORA-FLEET-R059.3 Store pins durably per principal in the medulla store.
- [x] T213 ARBORA-FLEET-R059.2 Exempt pinned items from LRU eviction and idle expiry.
- [x] T214 ARBORA-FLEET-R059.4 Wire the pin and unpin manage operations and the session restore.
- [x] T215 ARBORA-FLEET-R059.5 Authorize a pin by load authority and keep the caller credential on every call.
- [x] T216 ARBORA-FLEET-R059.6 Refuse a pin with the stable codes.
- [x] T217 ARBORA-FLEET-R059.7 Show pinned tools in find and status.
- [x] T218 ARBORA-FLEET-R059.8 Audit each pin and add the tenant admin view.
- [x] T219 ARBORA-FLEET-R059.9 Prove pins survive eviction, expiry and restart through the served manage tool.
- [x] T220 ARBORA-FLEET-R059 A caller pins tools so they stay loaded across sessions and restarts (rollup).
- [x] T221 ARBORA-FLEET-R060.1 Add the coverage model and the registry source reader.
- [x] T222 ARBORA-FLEET-R060.2 Compare the registry with the catalog tool counts.
- [x] T223 ARBORA-FLEET-R060.3 Wire coverage into the served status and the operator command.
- [x] T224 ARBORA-FLEET-R060.4 Refuse with a named reason for each uncovered connector.
- [x] T225 ARBORA-FLEET-R060.5 Prove a missing or empty connector fails the served status.
- [x] T278 ARBORA-FLEET-R060.6 An unreadable registry names its cause.
- [x] T226 ARBORA-FLEET-R060 Every registered connector is multiplexed, and a coverage gate enforces it (rollup).
- [x] T227 ARBORA-FLEET-R061 A caller loads and unloads the tools of one connector group.
- [ ] T228 ARBORA-FLEET-R015.4 A Medulla `Mcp` foreign source is read through the existing source executor.
- [ ] T229 ARBORA-FLEET-R062 Fleet discovery and fleet calls never hang while the fleet comes up.
- [ ] T230 ARBORA-FLEET-R063 The find catalog op lists one server's tools with their schemas.
- [ ] T231 ARBORA-FLEET-R064 A fleet onboarding refusal names its engine operation and refusal code.
- [x] T279 ARBORA-FLEET-R064.1 A rejected pack import names every violation, even one the client cannot decode.
- [ ] T232 ARBORA-FLEET-R065 Engine, discovery and fleet report health on their own.
- [ ] T233 ARBORA-FLEET-R066 Parallel find and act calls do not hang under load.
- [x] T234 ARBORA-FLEET-R067 A shielded, shared verified fleet read caches even when every caller deadline is shorter; stale-while-refresh.
- [x] T235 ARBORA-FLEET-R068 Follow a child's tools/list pagination cursors to the last page.
- [x] T236 ARBORA-FLEET-R069 Remove the per-connector tool cap; bound each descriptor on its own.
- [ ] T9499 ARBORA-FLEET-R069.1 A sound tool descriptor is measured in one look. Size: S, 1 PR, 2 hours.
- [x] T237 ARBORA-FLEET-R070 Refresh a connector's catalog on list_changed, on probe TTL and by an explicit op, without a restart.
- [x] T238 ARBORA-FLEET-R071 Re-read a server once before refusing a fleet.call tool the cached catalog lacks.
- [x] T239 ARBORA-FLEET-R072 Serve each tool's schema and behaviour hints from the engine catalog.
- [x] T240 ARBORA-FLEET-R073.2 Keep only digests in process; read tool pages from the engine by server and name.
- [x] T283 ARBORA-FLEET-R073.1 Page one server's tools, or one named tool, from the engine behind the pin-lag guard.
- [x] T241 ARBORA-FLEET-R068.1 Page resources, resource templates and prompts like tools.
- [x] T242 ARBORA-FLEET-R070.1 Drop tools, prompts and skills a good probe no longer lists.
- [x] T243 ARBORA-FLEET-R074 Rank fleet discovery by rarity-weighted, stopword-free, plural-folded terms.
- [x] T244 ARBORA-FLEET-R075 Take a call deadline from call_timeout (call, server, operator), never the connect budget.
- [x] T245 ARBORA-FLEET-R076 Keep prompt title, arguments, _meta and every content block through the relay.
- [x] T246 ARBORA-FLEET-R076.1 Read a skill supporting file under its resource template.
- [x] T247 ARBORA-FLEET-R077 Arm per-call sessions, plan confirm-declaring tools, refuse a cancelled result typed.
- [x] T248 ARBORA-FLEET-R078 Compose the catalog off boot with retries; refuse retryably while it warms.
- [x] T9510 ARBORA-FLEET-R078.1 Read the finished packs of the own content and build none at a start.
- [ ] T249 ARBORA-FLEET-R080 Onboarding handshake explicit machine (rollup).
- [x] T250 ARBORA-FLEET-R080.1 Onboarding state model, transition function and typed held refusal.
- [x] T251 ARBORA-FLEET-R080.2 Retry after the process authority recovers.
- [x] T252 ARBORA-FLEET-R080.3 Describe the onboarding machine in the ontology.
- [x] T260 ARBORA-FLEET-R080.4 Wire the onboarding machine; hot-path proof.
- [x] T253 ARBORA-FLEET-R081 Catalog serving state machine (rollup).
- [x] T254 ARBORA-FLEET-R081.1 Catalog state model and transition function.
- [x] T255 ARBORA-FLEET-R081.2 Derive readiness flags from the catalog state.
- [x] T256 ARBORA-FLEET-R081.3 Describe the catalog machine in the ontology.
- [x] T261 ARBORA-FLEET-R081.4 Wire the catalog machine; hot-path proof.
- [ ] T257 ARBORA-FLEET-R082 Connector desired status machine; authorization projection (rollup).
- [x] T258 ARBORA-FLEET-R082.1 Desired-status machine with typed refusal.
- [x] T259 ARBORA-FLEET-R082.2 Project the authorization outcome from the medulla decision.
- [x] T262 ARBORA-FLEET-R082.3 Describe the desired-status machine in the ontology; hot-path proof.
- [ ] T263 [US1] ARBORA-FLEET-R083 Tool, skill and operation ranking asks medulla; the lexical floor is the received fallback (rollup). Size: L, 5 PRs, 1 day.
- [ ] T264 [US1] ARBORA-FLEET-R083.1 The ranking port and the single lexical floor. Size: M, 1 PR, 5 hours.
- [ ] T265 [US1] ARBORA-FLEET-R083.2 Intent tools and the intent resolver ask the port. Size: M, 1 PR, 4 hours.
- [ ] T266 [US1] ARBORA-FLEET-R083.3 Fleet discovery, catalog items and connector operations ask the port. Size: M, 1 PR, 4 hours.
- [ ] T267 [US1] ARBORA-FLEET-R083.4 Delete the other scorers. Size: S, 1 PR, 2 hours.
- [ ] T268 [US1] ARBORA-FLEET-R083.5 Ranking served proof and degradation evidence. Size: S, 1 PR, 3 hours.
- [ ] T269 [US1] ARBORA-FLEET-R015.5 An allowed decision whose audit write failed is refused with that cause. Size: XS, 1 PR, 1 hour.
- [ ] T271 [US1] ARBORA-FLEET-R015.6 A connector's destructive declaration decides at the door; no argument lifts the plan requirement. Size: XS, 1 PR, 1 hour.
- [x] T272 [US1] ARBORA-FLEET-R084 The fleet serves the city layout read from the engine world view. Size: S, 1 PR, 2 hours.
- [ ] T273 [US1] ARBORA-FLEET-R085 A sandbox fleet profile fills the catalog without external credentials (rollup). Size: L, 2 PRs, 1 day.
- [x] T274 [US1] ARBORA-FLEET-R085.1 The fleet onboarding command reports each connector and exits non-zero only for the declared set. Size: S, 1 PR, 2 hours.
- [x] T275 [US1] ARBORA-FLEET-R086 The fleet serves graph neighbourhoods as city chunks. Size: S, 1 PR, 2 hours.
- [x] T276 [US1] ARBORA-FLEET-R087 The fleet serves the city edit layer. Size: S, 1 PR, 2 hours.
- [x] T277 [US1] ARBORA-FLEET-R088 The fleet serves the city mapping registry, growth rules and seed. Size: S, 1 PR, 2 hours.
- [ ] T280 [US1] ARBORA-FLEET-R015.7 Built-in content-pack imports leave the connector onboarding budget whole. Size: XS, 1 PR, 1 hour.
- [ ] T355 [US1] ARBORA-FLEET-R015.8 Arbora's own shipped publications run unattended at the digest Arbora ships. Size: S, 1 PR, 3 hours.
- [x] T281 [US1] ARBORA-FLEET-R089 Per-connector connection state is a served read. Size: XS, 1 PR, 1 hour.
- [x] T282 [US1] ARBORA-FLEET-R024.12 The deploy rollback acts through one governed fleet call. Size: XS, 1 PR, 1 hour.
- [x] T283 [US1] ARBORA-FLEET-R024.13 The scale actuator applies a typed request through one governed fleet call. Size: S, 1 PR, 2 hours.
- [ ] T9483 [US1] ARBORA-FLEET-R162 Let a component without a connector not stop the catalog.
- [x] T284 [US1] ARBORA-FLEET-R024.14 The scale reconciler runs over engine WorkItems. Size: M, 1 PR, 4 hours.
- [x] T285 [US1] ARBORA-FLEET-R024.15 The scale authority snapshot is read from graph nodes. Size: S, 1 PR, 2 hours.
- [x] T286 [US1] ARBORA-FLEET-R024.16 The scale verdict is the engine's decision. Size: S, 1 PR, 2 hours.
- [x] T287 [US1] ARBORA-FLEET-R024.17 An operator sets the scaling inventory through one governed write. Size: S, 1 PR, 2 hours.
- [x] T288 [US1] ARBORA-FLEET-R024.18 Every scale WorkItem ends in a terminal state. Size: S, 1 PR, 2 hours.
- [ ] T289 [US1] ARBORA-FLEET-R024.19 The scale execution record is an explicit state machine. Size: M, 1 PR, 3 hours.
- [ ] T290 [US1] ARBORA-FLEET-R024.20 The scale authority execution record is an explicit state machine. Size: S, 1 PR, 2 hours.
- [x] T291 [US1] ARBORA-FLEET-R090 The fleet serves each connector's classes and capabilities
- [ ] T292 [US1] ARBORA-FLEET-R091 A multiplexer child connection is an explicit state machine. Size: M, 1 PR, 3 hours.
- [x] T9740 [US1] ARBORA-FLEET-R091.2 Refuse a call at once when its connector does not come back. Size: S, 1 PR, 1 hour.
- [x] T9743 [US1] ARBORA-FLEET-R101.72 The readers set for a configured server hold. Bound to tests/fleet/test_configured_fleet.py::test_the_readers_set_for_a_configured_server_hold_at_its_address. Size: S, 1 PR, 1 hour.
  - Files: `arbora/fleet/child_resilience.py`.
- [ ] T293 [US1] ARBORA-FLEET-R091.1 The child transport circuit breaker is an explicit state machine. Size: S, 1 PR, 2 hours.
- [x] T282 [US1] ARBORA-FLEET-R085.2 The sandbox fleet profile holds one fixture profile per city role. Size: S, 1 PR, 2 hours.
- [x] T294 [US1] ARBORA-FLEET-R092 Every ecosystem capability runs correctly on the first try from a small model (rollup). Size: S, 1 PR, 2 hours.
- [x] T295 [US1] ARBORA-FLEET-R092.1 The find tool returns a ready-to-copy minimal example call for every operation. Size: S, 1 PR, 2 hours.
- [x] T296 [US1] ARBORA-FLEET-R092.2 A refusal names the exact fix: the expected shape, the missing param and the valid values. Size: S, 1 PR, 2 hours.
- [x] T297 [US1] ARBORA-FLEET-R092.3 A natural-language `intent` resolves to one operation, or returns ranked candidates with examples. Size: S, 1 PR, 2 hours.
- [x] T298 [US1] ARBORA-FLEET-R092.4 A preview result states the exact resubmit call. Size: S, 1 PR, 2 hours.
- [x] T299 [US1] ARBORA-FLEET-R092.5 Tool descriptions are length-bounded and example-led. Size: S, 1 PR, 2 hours.
- [x] T300 [US1] ARBORA-FLEET-R092.6 A dedicated tool is added only when the measured failure rate demands it. Size: S, 1 PR, 2 hours.
- [ ] T301 [US1] ARBORA-FLEET-R093 The first-try task suite covers every registered operation family (rollup). Size: S, 1 PR, 2 hours.
- [x] T302 [US1] ARBORA-FLEET-R093.1 Task format: prompt, machine-checkable outcome and call budget. Size: S, 1 PR, 2 hours.
- [x] T303 [US1] ARBORA-FLEET-R093.2 A new operation family without a task fails the coverage check. Size: S, 1 PR, 2 hours.
- [x] T304 [US1] ARBORA-FLEET-R093.3 Tasks run only against the no-auth sandbox with fixture connectors. Size: S, 1 PR, 2 hours.
- [x] T305 [US1] ARBORA-FLEET-R093.4 The seed suite holds one task for each capability area. Size: S, 1 PR, 2 hours.
- [ ] T306 [US1] ARBORA-FLEET-R094 The harness runs the suite through an MCP client and scores it (rollup). Size: S, 1 PR, 2 hours.
- [x] T307 [US1] ARBORA-FLEET-R094.1 The model is a profile parameter, and the endpoint is never written in the repository. Size: S, 1 PR, 2 hours.
- [x] T308 [US1] ARBORA-FLEET-R094.2 Each task scores first-try success, call count and one failure kind. Size: S, 1 PR, 2 hours.
- [x] T309 [US1] ARBORA-FLEET-R094.3 A recorded transcript replays to a byte-identical report. Size: S, 1 PR, 2 hours.
- [x] T310 [US1] ARBORA-FLEET-R094.4 The report carries the regression comparison and the seam to the release gate. Size: S, 1 PR, 2 hours.
- [x] T311 [US1] ARBORA-FLEET-R094.5 The eval run is an explicit state machine in the harness. Size: S, 1 PR, 2 hours.
- [ ] T312 [US1] ARBORA-FLEET-R095 Two read-only discovery operations, `fleet.servers` and `fleet.tools`. Size: S, 1 PR, 2 hours.
- [ ] T313 [US1] ARBORA-FLEET-R096 Serve reachable servers whether or not their pack is admitted. Size: M, 1 PR, 4 hours.
- [ ] T314 ARBORA-FLEET-R052.6 Deliver the requirement in requirements.md.
- [ ] T315 [US1] ARBORA-FLEET-R097 The fleet-catalog writer citation names a module that exists. Size: S, 1 PR, 2 hours.
- [ ] T316 [US1] ARBORA-FLEET-R098 Skill graphs become a catalog kind served from the engine's skill rows. Size: M, 2 PRs, 8 hours.
- [ ] T317 ARBORA-FLEET-R041.20.1 The production passes wire the renewing host's authority into the pass: lease-backed renewing hook beside `ProcessAuthority`, wired at the one-shot and warm-up construction sites, bound to the three tests in test-spec.md.
- [ ] T318 ARBORA-FLEET-R029.2 Prove the served tool table holds exactly the ToolSpec families, serve the RLM operation outside the table through act, and keep its declared external-dependency citation outside the ToolSpec universe, bound to the tests in test-spec.md.
- [ ] T319 [US1] ARBORA-FLEET-R099 Use cases are served as prompts, out of the box (rollup). Size: S, 1 PR, 2 hours.
- [ ] T320 [US1] ARBORA-FLEET-R099.1 Each question is a prompt. Size: M, 1 PR, 4 hours.
- [ ] T321 [US1] ARBORA-FLEET-R099.2 Native questions are enabled at first start. Size: S, 1 PR, 2 hours.
- [ ] T322 [US1] ARBORA-FLEET-R099.3 Connector questions follow onboarding. Size: M, 1 PR, 4 hours.
- [ ] T323 [US1] ARBORA-FLEET-R099.4 arbora's out-of-the-box agents are catalogue agents. Size: S, 1 PR, 2 hours.
- [ ] T324 [US1] ARBORA-FLEET-R099.5 The bundled catalogue is built, not committed, and has one schema. Size: M, 1 PR, 4 hours.
- [ ] T9725 [US1] ARBORA-FLEET-R099.10 A plan that works again and again is offered as a saved workflow. Bound to tests/test_usecase_workflows.py::test_a_plan_that_works_three_times_is_offered_once. Size: M, 1 PR, 8 hours. Release: the release after the current one.
- [x] T325 [US1] ARBORA-FLEET-R100 A use case is a graph of steps, and its changes are named before it runs. Size: L, 2 PRs, 8 hours.
- [ ] T327 [US1] ARBORA-FLEET-R041.22 Deliver built-connector admission: a built pack enters the fleet only through the R041 admission with recorded human approval; served surfaces count in the R040.3 census.
- [ ] T9115 [US1] ARBORA-FLEET-R041.23 A pass onboards each registered connector that the engine does not hold.
- [ ] T9488 [US1] ARBORA-FLEET-R041.27 Arbora takes the finished pack of a connector.
- [ ] T9489 [US1] ARBORA-FLEET-R041.28 A start compares the whole fleet with one answer of the engine.
- [ ] T329 [US1] ARBORA-FLEET-R101 Rollup: both server classes (rollup).
- [ ] T330 [US1] ARBORA-FLEET-R101.1 Behavior: the class is decided before any connection.
- [x] T9588 [US1] ARBORA-FLEET-R101.55 A call that meets a change in the connector is told so. Size: S, 1 PR, 3 hours.
- [x] T9594 [US1] ARBORA-FLEET-R101.56 A connector that is not ready names its real state. Size: S, 1 PR, 4 hours.
  - Files: `arbora/api/invoke/milder_effect.py`, `arbora/api/invoke/pipeline.py`, `arbora/fleet/release_proof.py`, `arbora/fleet/asked_calls.py`, `arbora/fleet/gateway_ops.py`.
  - Tests: `tests/api/test_milder_effect.py`, `tests/fleet/test_unread_connector.py`.
- [ ] T9541 [US1] ARBORA-FLEET-R101.54 A person states the effect of an outside tool whose server states none.
- [ ] T331 [US1] ARBORA-FLEET-R101.2 Behavior: an operator admits a pending server as external.
- [ ] T332 [US1] ARBORA-FLEET-R101.3 Behavior: a changed definition holds its tool.
- [ ] T333 [US1] ARBORA-FLEET-R101.4 Behavior: the operator declares the upstream auth.
- [ ] T334 [US1] ARBORA-FLEET-R101.5 Rule: no arbora or caller credential reaches a non-connector.
- [ ] T335 [US1] ARBORA-FLEET-R101.6 Rule: an external server serves under least authority.
- [ ] T336 [US1] ARBORA-FLEET-R101.7 Behavior: external text is marked untrusted.
- [ ] T337 [US1] ARBORA-FLEET-R101.8 Rule: a stdio external server sees only its declared environment.
- [ ] T338 [US1] ARBORA-FLEET-R101.9 Behavior: fleet.servers reports class, reason and the admit call.
- [ ] T339 [US1] ARBORA-FLEET-R101.10 Behavior: servers change at run time through a served operation.
- [ ] T340 [US1] ARBORA-FLEET-R101.11 Rule: a literal secret of the fleet file is never taken.
- [ ] T341 [US1] ARBORA-FLEET-R101.12 Wiring: the registry and operations are bound at boot.
- [ ] T342 [US1] ARBORA-FLEET-R101.13 Hot-path proof: both classes side by side.
- [ ] T343 [US1] ARBORA-FLEET-R101.14 Planned: an external stdio server runs in the sandbox.
- [ ] T344 [US1] ARBORA-FLEET-R101.15 Planned: the registry record is a typed engine record.
- [ ] T345 [US1] ARBORA-FLEET-R101.16 Planned: removal deletes the record through DeregisterServer.
- [ ] T9122 [US1] ARBORA-FLEET-R101.30 Every server that the deployment names is served as soon as its handshake succeeds.
- [ ] T9492 [US1] ARBORA-FLEET-R101.30.1 Decide the first answer of each server in one state machine.
- [ ] T9560 [US1] ARBORA-FLEET-R101.30.2 Ask a server whose pack arbora holds for its release first.
  - Files: `arbora/fleet/first_answer_machine.py`, `arbora/fleet/fleet_start.py`.
  - Docs: n/a: no new way to use arbora
- [ ] T9123 [US1] ARBORA-FLEET-R101.31 The cost of one fleet call does not grow with the fleet.
- [ ] T9195 [US1] ARBORA-FLEET-R101.32 A server whose entry left the fleet file is not served.
- [ ] T9124 [US1] ARBORA-FLEET-R101.26 A running call goes on while its own admission holds.
- [ ] T9125 [US1] ARBORA-FLEET-R101.27 A configured connector is served before its release is proven.
- [ ] T9483 [US1] ARBORA-FLEET-R101.40 An administrator confirms the tools of a connector without a proven pack once. Size: S, 1 PR, 3 hours.
- [ ] T9487 [US1] ARBORA-FLEET-R101.41 What the engine took away is refused at the next call. Size: S, 1 PR, 3 hours.
- [ ] T9493 [US1] ARBORA-FLEET-R101.41.1 The kept list never decides what a call may do. Size: S, 1 PR, 2 hours.
- [ ] T9494 [US1] ARBORA-FLEET-R067.4 The list of components is read again only for a connector whose pack has changed. Size: M, 1 PR, 5 hours.
- [ ] T9488 [US1] ARBORA-FLEET-R101.42 What one process takes from a connector counts in every process. Size: S, 1 PR, 3 hours.
- [ ] T9489 [US1] ARBORA-FLEET-R101.43 Only who could use a tool learns why nobody can use it now. Size: S, 1 PR, 2 hours.
- [x] T9539 [US1] ARBORA-FLEET-R101.52 What a connector said before it was replaced decides about no call. Size: S, 1 PR, 3 hours.
- [ ] T9490 [US1] ARBORA-FLEET-R101.44 A Python child loads no module from the folder in which arbora runs. Size: S, 1 PR, 1 hour.
- [ ] T9491 [US1] ARBORA-FLEET-R101.45 A running call ends when its connector is switched off. Size: M, 1 PR, 6 hours.
- [ ] T9492 [US1] ARBORA-FLEET-R101.46 Calls of one person to one connector share a session. Size: M, 1 PR, 8 hours.
- [ ] T9497 [US1] ARBORA-FLEET-R101.47 One table says whether a connector may be used now. Size: S, 1 PR, 4 hours.
- [ ] T9504 [US1] ARBORA-FLEET-R101.48 A connector that demands a listener key gets it from arbora, and no other server does. Size: M, 1 PR, 6 hours.
- [x] T9522 [US1] ARBORA-FLEET-R101.49 Rule: a server that arbora may not reach is refused where a person sees it. Size: S, 1 PR, 4 hours.
- [x] T9523 [US1] ARBORA-FLEET-R101.50 Behavior: arbora shows which tools a connector leaves out, and why. Size: XS, 1 PR, 1 hour.
- [ ] T9126 [US1] ARBORA-FLEET-R101.28 An external server of the fleet file is held at what it served first.
- [ ] T621 [US1] ARBORA-FLEET-R101.18 An unread registry is reported, and the configured servers stay served.
- [ ] T9180 [US1] ARBORA-FLEET-R101.21 The service credential of arbora goes only to an address that the deployment names.
- [ ] T9181 [US1] ARBORA-FLEET-R101.22 Planned: a start of a local command by a person who is no administrator needs an approval.
- [ ] T9182 [US1] ARBORA-FLEET-R101.23 Planned: each connector gets a login token of its own.
- [ ] T9183 [US1] ARBORA-FLEET-R101.24 Planned: connections to connectors inside a cluster are encrypted.
- [ ] T9184 [US1] ARBORA-FLEET-R101.25 A server gets only the secrets that the deployment gives it.
- [ ] T328 [US1] ARBORA-FLEET-R102 Compose the admitted connectors' prompts, skills and resources into the door's standard lists. Bound to tests/mcp_server/test_door_lists_connector_content.py::test_standard_lists_include_admitted_connector_prompts_and_resources.
- [ ] T346 [US1] ARBORA-FLEET-R121 Capability binding replaces every connector name in the served callers. Size: L, 3 PRs, 24 hours.
- [ ] T347 [US1] ARBORA-FLEET-R122 Dashboard cards, protocol enforcement and eager-load lists travel in the connector's pack. Size: M, 2 PRs, 8 hours.
- [ ] T348 [US1] ARBORA-FLEET-R123 A refused release leaves the last good declaration; removal drops one connector only. Size: S, 1 PR, 3 hours.
- [ ] T349 [US1] ARBORA-FLEET-R124 The connector-name hook with names derived from the registry. Size: S, 1 PR, 3 hours.
- [ ] T350 [US1] ARBORA-FLEET-R125 The fixture connector lifecycle proof. Size: M, 1 PR, 4 hours.
- [ ] T351 [US1] ARBORA-FLEET-R126 Sensitive capabilities, operator choice and declared environment prefixes. Size: M, 1 PR, 4 hours.
- [ ] T620 [US1] ARBORA-FLEET-R129 The operation `secrets.sync` composes `secrets.get` and `secrets.set`, writes only missing keys and returns no value. Size: M, 1 PR, 4 hours.
- [ ] T352 [US1] ARBORA-FLEET-R127 A case is served exactly when it can run. Size: M, 1 PR.
- [ ] T353 [US1] ARBORA-FLEET-R128 Every agent has a use case and every use case names existing agents. Size: S, 1 PR.

- [ ] T354 [US1] ARBORA-FLEET-R121 Capability binding replaces every connector name in the served callers. Size: L, 3 PRs, 24 hours.
- [ ] T342 [US1] ARBORA-FLEET-R122 Dashboard cards, protocol enforcement and eager-load lists travel in the connector's pack. Size: M, 2 PRs, 8 hours.
- [ ] T343 [US1] ARBORA-FLEET-R123 A refused release leaves the last good declaration; removal drops one connector only. Size: S, 1 PR, 3 hours.
- [ ] T344 [US1] ARBORA-FLEET-R124 The connector-name hook with names derived from the registry. Size: S, 1 PR, 3 hours.
- [ ] T345 [US1] ARBORA-FLEET-R125 The fixture connector lifecycle proof. Size: M, 1 PR, 4 hours.
- [ ] T9100 [US1] ARBORA-FLEET-R129.1 Make secrets.sync one run machine with a re-read before each write. Size: M, 1 PR, 4 hours.
- [x] T9101 [US1] ARBORA-FLEET-R100.1 RETIRED: a use case has no phases that a client follows. The graph of its run holds the order, and each change waits for its approval inside the run.
- [ ] T9102 [US1] ARBORA-FLEET-R127.1 Name the reconcile function and the serving edges of a use-case prompt. Size: S, 1 PR, 3 hours.
- [ ] T9103 [US1] ARBORA-FLEET-R127.2 Replace the two admission readers with one projection. Size: M, 1 PR, 4 hours.
- [ ] T9104 [US1] ARBORA-FLEET-R102.1 Merge the three list-changed trackers into one ledger. Size: M, 1 PR, 4 hours.
- [ ] T9190 [US1] ARBORA-FLEET-R103 Behavior: a connector learns from arbora who approved the call that it runs.
- [ ] T9191 [US1] ARBORA-FLEET-R103.1 Rule: a proof belongs to one running call and counts once.
- [ ] T9192 [US1] ARBORA-FLEET-R103.2 Behavior: one route redeems a proof, for the identity of a connector only.
- [ ] T9193 [US1] ARBORA-FLEET-R103.3 Behavior: the chart gives each connector an identity of its own.
- [ ] T9194 [US1] ARBORA-FLEET-R103.4 Planned: one approval covers a named group of calls.
- [x] T9514 [US1] ARBORA-FLEET-R103.5 Behavior: arbora signs an approved call for a connector that shares a key with it.
- [x] T9515 [US1] ARBORA-FLEET-R103.6 Rule: a connector call without a result says whether it may have run.
- [x] T9517 [US1] ARBORA-FLEET-R103.7 Behavior: a connector learns that nobody looked at a call that arbora approved by itself.
- [x] T9585 [US1] ARBORA-FLEET-R103.9 Rule: a refusal that a connector returns is an error with its code.
  - Files: `arbora/fleet/child_outcome.py`, `arbora/fleet/proxied_calls.py`.
  - Tests: `tests/fleet/test_lost_answer.py`.
- [x] T9518 [US1] ARBORA-FLEET-R103.8 Rule: the bypass covers a tool that destroys only when its connector rules money out.
- [ ] T9105 [US1] ARBORA-FLEET-R130 Drop or map the manifest actions the installed client does not serve. Size: S, 1 PR, 4 hours.
- [ ] T9106 [US1] ARBORA-FLEET-R131 Re-anchor the city coverage fixture on classes the installed engine serves. Size: S, 1 PR, 4 hours.
- [ ] T9107 [US1] ARBORA-FLEET-R132 Bind the engine's reconciliation receipt in the deployed-surface composition. Size: S, 1 PR, 4 hours.
- [ ] T9108 [US1] ARBORA-FLEET-R133 Restore the three wire invariants the pin cutover removed as tests on the 3.3.6 path. Size: S, 1 PR, 4 hours.
- [ ] T9109 [US1] ARBORA-FLEET-R134 Remove the pin-lag markers for capabilities the pinned engine serves. Size: S, 1 PR, 4 hours.
- [ ] T9121 [US1] ARBORA-FLEET-R140.1 The three transports serve computer-use calls through one invoke pipeline. Size: S, 1 PR, 2 hours.
- [ ] T9122 [US1] ARBORA-FLEET-R140.2 The served annotation decides the effect class at the door. Size: S, 1 PR, 2 hours.
- [ ] T9123 [US1] ARBORA-FLEET-R140.3 Target-changing dispatch passes the approval gate before target contact. Size: S, 1 PR, 2 hours.
- [ ] T9124 [US1] ARBORA-FLEET-R140.4 Connector refusals pass through the door unchanged. Size: S, 1 PR, 1 hour.
- [ ] T9125 [US1] ARBORA-FLEET-R140.5 The fleet call handler is the one attachment point for the gate. Size: S, 1 PR, 1 hour.
- [ ] T9126 [US1] ARBORA-FLEET-R140.6 The observation path adds no gate and no preview. Size: S, 1 PR, 1 hour.
- [ ] T9127 [US1] ARBORA-FLEET-R140.7 The bound test enforces the served phase caps. Size: M, 1 PR, 4 hours.
- [ ] T9016 [US1] ARBORA-FLEET-R100.3 A use-case run that installs packs asks for one approval that covers each pack admission.
- [x] T9704 [US1] ARBORA-FLEET-R100.4 A person starts a use case by its name, and its agents do its steps. Bound to tests/test_usecase_run_graphs.py::test_each_step_has_the_agent_that_the_case_names. Size: M, 1 PR, 8 hours.
- [ ] T9699 [US1] ARBORA-FLEET-R099.6 Each use case that can run is a stored workflow of the engine. Bound to tests/test_usecase_workflows.py::test_each_case_is_registered_once_and_changes_with_its_catalogue. Size: M, 2 PRs, 16 hours.
- [ ] T9730 [US1] ARBORA-FLEET-R099.12 A stored workflow is found and shown with its timetable. Bound to tests/test_usecase_workflows.py::test_find_shows_a_workflow_with_its_prompt_and_its_timetable. Size: S, 1 PR, 4 hours.
- [x] T9700 [US1] ARBORA-FLEET-R099.7 A prompt and a name start the same workflow. Bound to tests/scenarios/test_use_case_prompt_real_boot.py::test_a_prompt_and_a_name_start_the_same_agents_and_both_end. Size: M, 1 PR, 8 hours.
- [ ] T9701 [US1] ARBORA-FLEET-R099.8 A workflow follows its agents when they change. Bound to tests/test_usecase_workflows.py::test_a_changed_agent_gives_new_versions_and_a_person_confirms_their_own. Size: M, 1 PR, 8 hours.
- [x] T9702 [US1] ARBORA-FLEET-R099.9 The number of tools of a case has no limit of its own. Bound to tests/test_usecase_workflows.py::test_a_case_with_many_tools_is_served. Size: S, 1 PR, 1 hour.
- [ ] T9703 [US1] ARBORA-FLEET-R099.11 No release goes out without a real pin of the catalogue. Bound to tests/test_usecase_catalogue_pin.py::test_a_pin_of_zeros_and_a_package_without_the_catalogue_are_refused. Size: S, 1 PR, 3 hours.
  - Files: new: `arbora/fleet/usecase_install.py`, new: `arbora/api/ops/governed.py`, new: `tests/fleet/test_usecase_install.py`.
  - Types: `propose_install(context, usecase_id: str, version: str, packs: list[PackRef]) -> InstallProposal` with `PackRef` (`pack_id: str`, `version: str`, `digest: str`) and `InstallProposal` (`parent_action_id: str`, `child_action_ids: list[str]`).
  - Wire: uses the three governed methods of the engine; params of `usecase.install`: `{usecase_id, version, covers: [{kind, bound_digest}]}`. Wire change: no.
  - Refusal triggers: GOVERNED_PARAMS_INVALID: the packs and their work-item kinds need more than 64 entries, checked before anything is proposed (new entry in `arbora/api/engine_errors.py`); GOVERNED_DIGEST_MISMATCH: the digest the caller bound differs from the stored bound digest (declared in `arbora/api/engine_errors.py`); GOVERNED_APPROVER_NOT_AUTHORIZED: the caller holds no scope of the kind approver scopes (declared in `arbora/api/engine_errors.py`); GOVERNED_EXPIRED: the approval or the execute deadline lapsed (declared in `arbora/api/engine_errors.py`)
  - Machine: n/a: the row holds no lifecycle and stores no state of its own
  - Storage: n/a: the row writes no record of its own Migration: none.
  - Flags: no feature flag and no setting; the code ships in every arbora build profile.
  - Semantics: concurrency: the engine serializes edges per action; idempotency: the propose is idempotent by `(tenant, kind, bound_digest)` so a retry finds the same actions; durability: the actions are engine records.
  - Limits: at most 64 covered children per parent; the parent pending TTL is the kind default of 604800 s.
  - Observability: trace event `usecase_install_proposed` with the parent id and the child count.
  - Security: proposing needs scope `governance:propose`; approving needs a scope of the kind approver scopes; the actions are tenant-scoped and a foreign tenant reads them as absent.
  - Out of scope: the machine and the cover rule (the engine), the admission itself (ARBORA-FLEET-R135.2) and any blanket approval.
  - Accept: `uv run pytest tests/fleet/test_usecase_install.py -k test_one_parent_approval_covers_each_pack_by_digest_and_not_a_pack_outside_the_list`.
  - Docs: n/a: the operation and its refusals are documented by the generated registry and these rows
- [ ] T9017 [US1] ARBORA-FLEET-R135 Pack admission is a governed action (rollup) (rollup). Deliver through its children.
- [ ] T9018 [US1] ARBORA-FLEET-R135.1 Arbora declares the kinds pack.admit and usecase.install.
  - Files: new: `arbora/governed/declare.py`, new: `arbora/governed/kinds/pack.admit.json`, new: `arbora/governed/kinds/usecase.install.json`, new: `tests/fleet/test_pack_admission_governed.py`.
  - Types: `ensure_kinds(context) -> list[str]` returning the kinds it proposed; declaration JSON keys are the fields of `GovernedActionKindDecl` (`kind`, `owner`, `effect_class`, `approver_rule`, `approver_scopes`, `by_reference`, `self_approval`, `scope`, `pending_ttl_s`, `execute_deadline_s`, `revocable`, `params_schema`, `preview`, `executor`, `secret_bearing`); the engine gives `revision`.
  - Wire: declaration params of the engine declaration kind; Wire change: no.
  - Refusal triggers: GOVERNED_KIND_UNKNOWN: the kind is not declared for the tenant (declared in `arbora/api/engine_errors.py`); TRANSITION_REFUSED: the engine refused an edge that is not legal in the action state (declared in `arbora/api/engine_errors.py`)
  - Machine: n/a: the row holds no lifecycle and stores no state of its own
  - Storage: the declarations are engine records; the two JSON files are packaged data. Migration: none; a tenant without the declaration gets it at the next start.
  - Flags: no feature flag and no setting; the code ships in every arbora build profile.
  - Semantics: concurrency: two starts may both propose and the engine idempotency by bound digest returns one action; idempotency: an unchanged declaration is skipped; durability: engine records.
  - Limits: 2 kinds of this row, at most 32 declaration files; `approver_scopes` 1 entry each; TTL values inside the engine ranges (pending 60 to 2592000 s, execute 5 to 3600 s).
  - Observability: trace event `governed_kind_declared` with the kind and the declaration digest.
  - Security: the declaration proposal runs as the arbora service identity; weakening a declaration needs the approval of the one it replaces (engine rule); declarations are tenant-scoped.
  - Out of scope: the declaration machine (the engine) and the admission flow (ARBORA-FLEET-R135.2).
  - Accept: `uv run pytest tests/fleet/test_pack_admission_governed.py -k test_ensure_kinds_proposes_each_declaration_once_and_skips_an_unchanged_one`.
  - Docs: n/a: the operation and its refusals are documented by the generated registry and these rows
- [ ] T9019 [US1] ARBORA-FLEET-R135.2 A pack is admitted only through an approved pack.admit action.
  - Files: new: `arbora/fleet/pack_admission.py`, `arbora/api/ops/fleet.py`, new: `arbora/governed/declare.py`, new: `tests/fleet/test_pack_admission_governed.py`.
  - Types: `admit_pack(context, pack: PackRef, parent_action_id: str | None) -> AdmissionResult` with `AdmissionResult` (`action_id: str`, `state: str`, `imported: bool`).
  - Wire: operation `fleet.pack.admit` params `{pack_id, version, digest, parent_action_id?}`; answer `{action_id, state, imported}`. Wire change: yes (one operation).
  - Refusal triggers: GOVERNED_DIGEST_MISMATCH: the digest the caller bound differs from the stored bound digest (declared in `arbora/api/engine_errors.py`); GOVERNED_ALREADY_SPENT: `begin` was already applied to the action (declared in `arbora/api/engine_errors.py`); GOVERNED_EXPIRED: the approval or the execute deadline lapsed (declared in `arbora/api/engine_errors.py`); GOVERNED_SELF_APPROVAL: the approver is the proposer, its delegate or the executor (declared in `arbora/api/engine_errors.py`)
  - Machine: the machine is the engine one: states proposed, previewed, approved, denied, withdrawn, expired, executing, applied, failed, revoked; arbora applies only `begin`, `finish_ok` and `finish_err` as the executor.
  - Storage: no arbora store; the action is the record. Migration: a pack admitted before the cutover is read as `Applied` with evidence `migration` by the engine pass of `MEDULLA-UNIFIED-DATA-PLANE-R766.2`.
  - Flags: no feature flag and no setting; the code ships in every arbora build profile.
  - Semantics: concurrency: `begin` succeeds once under concurrency (engine compare-and-set); idempotency: propose is idempotent by `(tenant, kind, bound_digest)`; durability: every edge is an engine audit event.
  - Limits: manifest at most 256 kinds and 4096 tools; `begin` to `finish` within the 60 s execute deadline.
  - Observability: counter `arbora_pack_admissions_total{state}` and trace events `pack_admit_proposed`, `pack_admit_begun`, `pack_admit_finished`.
  - Security: proposing needs `governance:propose`, approval needs `fleet:pack-approve` held by a distinct principal, `begin` runs as the arbora process identity; tenant-scoped.
  - Out of scope: the machine and guards (the engine), manifest registration of kinds (R945.5) and pack verification of signatures (existing admission checks stay).
  - Accept: `uv run pytest tests/fleet/test_pack_admission_governed.py -k test_a_pack_imports_only_after_a_distinct_approver_and_only_once_for_the_reviewed_digest`.
  - Docs: n/a: the operation and its refusals are documented by the generated registry and these rows
- [ ] T9020 [US1] ARBORA-FLEET-R136 Tenant provisioning is a governed action (rollup) (rollup). Deliver through its children.
- [ ] T9021 [US1] ARBORA-FLEET-R136.1 The tenant.provision action is the first approval and covers the first registrations.
  - Files: new: `arbora/governed/tenant_provision.py`, new: `tests/fleet/test_tenant_provision_governed.py`.
- [ ] T9111 [US1] ARBORA-FLEET-R137.1 Onboarding brings the agent facts in with the pack and checks their digest.
- [ ] T9112 [US1] ARBORA-FLEET-R137.2 One graph question answers who can use a tool and who acts.
- [ ] T9113 [US1] ARBORA-FLEET-R137.3 The fleet census states the agent coverage of each connector.
- [ ] T9114 [US1] ARBORA-FLEET-R137.4 Discovery names the agents and the acting agent of a fleet tool.
- [ ] T9115 [US1] ARBORA-FLEET-R137.5 Agent facts that contradict the served effect are refused.
- [ ] T9116 [US1] ARBORA-FLEET-R137.6 Agent coverage is wired and proven over MCP.
  - Files: new: `arbora/governed/tenant_provision.py`, new: `arbora/governed/kinds/tenant.provision.json`, new: `tests/fleet/test_tenant_provision_governed.py`.
  - Types: `propose_tenant(context, tenant: str, packs: list[PackRef]) -> InstallProposal`.
  - Wire: operation `tenant.provision` params `{tenant, packs}`; the engine governed methods. Wire change: yes (new operation).
  - Refusal triggers: GOVERNED_PARAMS_INVALID: more than 64 entries (new entry in `arbora/api/engine_errors.py`); TENANT_SCOPE_REQUIRED: the operator has no admin scope over tenants (declared in `arbora/api/engine_errors.py`); GOVERNED_APPROVER_NOT_AUTHORIZED: the caller holds no scope of the kind approver scopes (declared in `arbora/api/engine_errors.py`); GOVERNED_SELF_APPROVAL: the approver is the proposer, its delegate or the executor (declared in `arbora/api/engine_errors.py`); GOVERNED_ALREADY_SPENT: `begin` was already applied to the action (declared in `arbora/api/engine_errors.py`)
  - Machine: n/a: the row holds no lifecycle and stores no state of its own
  - Storage: n/a: the row writes no record of its own Migration: none.
  - Flags: no feature flag and no setting; the code ships in every arbora build profile.
  - Semantics: concurrency: the engine serializes edges; idempotency: propose is idempotent by bound digest; durability: engine records.
  - Limits: at most 64 covered entries; the first approval lives 604800 s.
  - Observability: trace event `tenant_provision_proposed` with the tenant and the cover count.
  - Security: the operator principal approves; a sole operator may self approve only through `ARBORA-OPS-R918.12` with fresh reauthentication; agents and service identities never approve; the tenant name is bound in the digest.
  - Out of scope: the self approval rule (the engine, `MEDULLA-ORCH-VOCAB-R821.13`) and the provisioning steps themselves.
  - Accept: `uv run pytest tests/fleet/test_tenant_provision_governed.py -k test_one_operator_approval_covers_the_twelve_kinds_and_the_default_packs`.
  - Docs: n/a: the operation and its refusals are documented by the generated registry and these rows
- [ ] T9128 [US1] ARBORA-FLEET-R140.8 write the evidence entries at the door; bind `tests/fleet/test_computer_use_sessions.py::test_each_event_has_one_entry_without_content_and_a_lost_store_stops_the_session` (planned).
- [ ] T9129 [US1] ARBORA-FLEET-R140.9 serve the session list and stop; bind `tests/fleet/test_computer_use_sessions.py::test_an_operator_lists_and_stops_sessions_of_the_own_tenant_only` (planned).
- [ ] T9130 [US1] ARBORA-FLEET-R140.10 choose the screen provider from the host record; bind `tests/fleet/test_computer_use_sessions.py::test_the_host_record_decides_one_provider_for_the_whole_session` (planned).
- [ ] T9210 [US1] ARBORA-FLEET-R150.1 A write capability names the concept it changes
- [ ] T9211 [US1] ARBORA-FLEET-R150.2 The door refuses a write to a system that is not the target
- [ ] T9212 [US1] ARBORA-FLEET-R150.3 A declared mirror may receive a copy and nothing else
- [ ] T9213 [US1] ARBORA-FLEET-R150.4 An operator reviews the precedence in one place
- [ ] T9214 [US1] ARBORA-FLEET-R150.5 An answer names its system of record and any fallback
- [ ] T9215 [US1] ARBORA-FLEET-R150.6 The precedence is proven through the served door
- [ ] T9208 [US3] ARBORA-FLEET-R160 Prove the rollup through its child rows. Size: S, 1 PR, 1 hour.
- [ ] T9200 [US3] ARBORA-FLEET-R160.1 The world record names the owner, the policy and the rights. Size: M, 1 PR, 4 hours.
- [x] T9201 [US3] ARBORA-FLEET-R160.2 The edit log is one ordered engine stream. Size: M, 1 PR, 6 hours.
- [ ] T9202 [US3] ARBORA-FLEET-R160.3 Snapshots and history keep the log short. Size: M, 1 PR, 6 hours.
- [ ] T9203 [US3] ARBORA-FLEET-R160.4 One confirmed grant covers the edits of a session. Size: M, 1 PR, 6 hours.
- [ ] T9204 [US3] ARBORA-FLEET-R160.5 A brush above 32 m has its own preview. Size: S, 1 PR, 3 hours.
- [ ] T9205 [US3] ARBORA-FLEET-R160.6 Every change of a world has its own preview. Size: L, 2 PRs, 10 hours.
- [ ] T9206 [US3] ARBORA-FLEET-R160.7 Wiring: the host binds one planet port and the registry lists eleven operations. Size: S, 1 PR, 2 hours.
- [ ] T9207 [US3] ARBORA-FLEET-R160.8 Hot-path proof: a session on the real engine. Size: M, 1 PR, 4 hours.
- [ ] T9209 [US3] ARBORA-FLEET-R161 The fleet serves the core projects of the ecosystem catalog. Size: S, 1 PR, 3 hours.
- [ ] T9216 [US1] ARBORA-FLEET-R123.1 Load 120 connectors completely within the limit.
  - Files: `arbora/fleet/fleet_start.py`, `arbora/fleet/onboarding_pass.py`, new: `tests/fleet/test_fleet_start_time_served.py`.
  - Outcome: The test must measure the cold and the warm start with 120 fixture connectors, five of them dead and five slow. It must read back tools, prompts, resources, resource templates, skills, ontology, agent templates, edges and SQL rows, compare each count with what the connector offered, and name the part that came last.
  - Accept: `pytest tests/fleet/test_fleet_start_time_served.py::test_a_fleet_is_completely_loaded_in_time -q`.
- [ ] T9561 [US1] ARBORA-FLEET-R123.2 Read one agent template for each prompt of a connector.
  - Files: `arbora/fleet/onboarding.py`, new: `tests/fleet/test_prompt_templates_served.py`.
  - Outcome: The test must import a pack with two prompts, one of them with an unknown tool, and compare the templates with the prompts after an upgrade and a removal.
  - Accept: `pytest tests/fleet/test_prompt_templates_served.py -q`.
- [x] T9217 [US1] ARBORA-FLEET-R041.25 RETIRED: the engine replaces the catalog of a pack in one commit.
- [ ] T9218 [US1] ARBORA-FLEET-R141 Add the case for joining and leaving.
  - Files: new: `arbora/usecase/person_lifecycle.py`, new: `tests/fleet/test_person_lifecycle.py`.
  - Outcome: The test must run the case against recorded connectors, approve each phase and compare the check with the profiles.
  - Refusal triggers: n/a: the row states no refusal.
  - Accept: `pytest tests/fleet/test_person_lifecycle.py::test_a_person_joins_and_every_system_is_read_again -q`.
- [ ] T9219 [US1] ARBORA-FLEET-R141.1 Read the service profiles.
  - Files: new: `arbora/usecase/person_lifecycle.py`, new: `tests/fleet/test_person_lifecycle.py`.
  - Outcome: The test must load a profile with an administrator role, one with a local account for a federated service and one for a new service.
  - Refusal triggers: LIFECYCLE_ADMIN_REFUSED, LIFECYCLE_SERVICE_UNKNOWN.
  - Accept: `pytest tests/fleet/test_person_lifecycle.py::test_an_administrator_role_is_refused_at_load_and_at_preview -q`.
- [ ] T9220 [US1] ARBORA-FLEET-R141.2 Add the step machine.
  - Files: new: `arbora/usecase/person_lifecycle.py`, new: `tests/fleet/test_person_lifecycle.py`.
  - Outcome: The test must try every pair of state and event, fail one step, start again and count the calls.
  - Refusal triggers: LIFECYCLE_TRANSITION_ILLEGAL, REVISION_CONFLICT.
  - Accept: `pytest tests/fleet/test_person_lifecycle.py::test_a_failed_step_is_read_again_and_sends_nothing_twice -q`.
- [ ] T9221 [US1] ARBORA-FLEET-R141.3 Keep passwords in the secrets provider.
  - Files: new: `arbora/usecase/person_lifecycle.py`, new: `tests/fleet/test_person_lifecycle.py`.
  - Outcome: The test must let a connector answer with a value and search every output for it.
  - Refusal triggers: LIFECYCLE_SECRET_PATH_EXISTS, LIFECYCLE_SECRET_LEAKED.
  - Accept: `pytest tests/fleet/test_person_lifecycle.py::test_no_password_is_in_a_plan_a_record_or_a_log -q`.
- [ ] T9222 [US1] ARBORA-FLEET-R141.4 Add leaving and undoing.
  - Files: new: `arbora/usecase/person_lifecycle.py`, new: `tests/fleet/test_person_lifecycle.py`.
  - Outcome: The test must compare the order of the calls, find an account that was there before the run untouched and find no delete call.
  - Refusal triggers: LIFECYCLE_DELETE_NEEDS_APPROVAL.
  - Accept: `pytest tests/fleet/test_person_lifecycle.py::test_leaving_removes_access_first_and_deletes_nothing -q`.
- [ ] T9223 [US1] ARBORA-FLEET-R142 Add the case for a list of songs.
  - Files: new: `arbora/usecase/song_list.py`, new: `tests/fleet/test_song_list.py`.
  - Outcome: The test must run a list with a found, a missing, an ambiguous and an unknown song against recorded connectors.
  - Refusal triggers: n/a: the row states no refusal.
  - Accept: `pytest tests/fleet/test_song_list.py::test_a_list_becomes_a_playlist_in_its_order -q`.
- [ ] T9224 [US1] ARBORA-FLEET-R142.1 Add the line machine.
  - Files: new: `arbora/usecase/song_list.py`, new: `tests/fleet/test_song_list.py`.
  - Outcome: The test must try every pair of state and event, two close matches, a missing source and a failed import.
  - Refusal triggers: SONG_LINE_TRANSITION_ILLEGAL, SONG_SOURCE_NOT_CONFIGURED.
  - Accept: `pytest tests/fleet/test_song_list.py::test_two_close_matches_are_never_guessed -q`.
- [ ] T9225 [US1] ARBORA-FLEET-R142.2 Complete the playlist by a schedule.
  - Files: new: `arbora/usecase/song_list.py`, new: `tests/fleet/test_song_list.py`.
  - Outcome: The test must run several turns, count the calls that write and see the schedule removed at the end.
  - Refusal triggers: n/a: the row states no refusal.
  - Accept: `pytest tests/fleet/test_song_list.py::test_a_turn_prepares_and_never_sends -q`.
- [ ] T9226 [US1] ARBORA-FLEET-R142.3 Read the list and write the report.
  - Files: new: `arbora/usecase/song_list.py`, new: `tests/fleet/test_song_list.py`.
  - Outcome: The test must read the same songs in both forms, a list that is too long, a line without an artist and a repeated song.
  - Refusal triggers: SONG_LIST_TOO_LONG.
  - Accept: `pytest tests/fleet/test_song_list.py::test_each_line_is_in_the_report_once -q`.
- [ ] T9227 [US1] ARBORA-FLEET-R141.5 Hand over the passwords.
  - Files: new: `tests/integration/test_person_lifecycle.py`.
  - Outcome: The test must make two accounts, one with a password, and search the plan, the record, the log and the chat for the value.
  - Refusal triggers: LIFECYCLE_SECRET_LEAKED.
  - Accept: `pytest tests/integration/test_person_lifecycle.py::test_a_password_is_only_in_the_own_entry -q`.
- [ ] T9228 [US1] ARBORA-FLEET-R141.6 Send the welcome.
  - Files: new: `tests/integration/test_person_lifecycle.py`.
  - Outcome: The test must refuse the message, approve it, repeat the run and find one message without a password.
  - Refusal triggers: LIFECYCLE_SECRET_LEAKED.
  - Accept: `pytest tests/integration/test_person_lifecycle.py::test_one_welcome_is_sent_after_its_approval -q`.
- [ ] T9229 [US1] ARBORA-FLEET-R150.7 Copy and compare.
  - Files: new: `tests/fleet/test_graph_mirror_copy.py`.
  - Outcome: The test must copy a graph to a stand-in store, cut the copy in the middle, change one record there, compare, repair, and read a graph in as a source.
  - Refusal triggers: MIRROR_WRITE_INVALID.
  - Accept: `pytest tests/fleet/test_graph_mirror_copy.py::test_a_copy_is_compared_and_repaired -q`.

- [ ] T9230 [US1] ARBORA-FLEET-R101.38 Name the address that `fleet.server.update` replaces.
  - Files: `arbora/api/ops/fleet.py`, `arbora/fleet/server_registry.py`.
  - Release: the release after the current one.
