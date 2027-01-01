# Test and release contract

## Clean-checkout path

On a supported Python version, clone this repository, run `uv sync --extra test`, then `uv run pytest`, `uv run ruff check .`, `uv run ruff format --check .`, and `uv run mypy arbora`. Run `uvx --from pre-commit==4.6.0 pre-commit run --all-files` for repository hooks. Contract tests use in-process fake public ports with deterministic data. They do not require a cluster, sibling checkout, credentials, or local inventory. Optional served tests may provision disposable dependencies in CI and must label that tier separately.

## Positive cases

| Test | Proof |
|---|---|
| Build a host with only installed public dependency packages | Core MCP and REST route tables load; optional capability availability is truthful. |
| Invoke identical read through MCP and REST | Same authorization, tenant filter, response semantic ID and source receipt. |
| Invoke a governed write through two entrypoints with same idempotency key | Exactly one downstream effect and one durable receipt. Duplicate call returns the same outcome. |
| Open UI co-service, reload catalog and close it | One FastMCP loop/multiplexer, no blocked loop or lost generation notification. |
| Package wheel and import it in a fresh environment | Console scripts resolve and declared extras control optional imports. |
| ARBORA-HOST-R019: mount the dashboard routes. Open `/ws/dashboard` and send a `subscribe` message | REST reads answer 200. The stream sends a snapshot, then an update scoped to the subscribed widgets. |

## Negative cases

| Test | Required refusal |
|---|---|
| Missing/expired principal, wrong tenant or scope, stale policy version | Deny before downstream effect; same error class on every surface. |
| Dependency public contract absent or wrong generation | Typed unavailable/mismatch result; no private-import fallback. |
| Duplicate server construction or co-service teardown race | No second authority; bounded shutdown and explicit failure. |
| Plant a forbidden a retired harness-package module or other private import | Package-layout check fails, including lazy import. |
| A route reimplements a stored task or graph operation | Architecture test detects a second persistence client/schema or unmatched action registration. |

## Quality and evidence

When code changes, run the repository's current CCCC, jscpd differential/census, dupehound changed/census, KISS and language-native gates. Use `.pre-commit-config.yaml` and the hosted scanner job. A new duplicate or complexity violation is fixed by reusing the owning module, not by a suppression or baseline reset. Evidence names the exact commit, command, package versions, CI run, artifact hash and representative served receipts. Compare the final remote head to that commit. If an optional/live tier is unavailable, keep acceptance pending and report the missing tier precisely.

## Served startup configuration acceptance

Run the installed launcher in an isolated workspace with controlled public dependency services.
Use seed 4109 to permute declaration ordering across 32 cases; normalized digests and refusal sets must match.
Probe a valid listener, then exercise missing, malformed, conflicting and undeclared names with zero process-start effects.
Check port boundaries 0, 1, 65535 and 65536 without printing resolved values.
Repeat after restart and compare safe evidence with the original configuration-schema acceptance.
These proposed scenarios have not been run; current helper tests do not establish their served results.

## Served installer and start acceptance

Proposed tests enter installed commands with disposable homes and controlled real services; direct helper calls are insufficient.
Use seed 4111 for 32 detection-order permutations across present, absent, malformed and version-mismatched harness installations.
Require identical normalized changes. Check unrelated file digests, absent-directory nonexistence and conditional-write conflict refusal.
Parse tool entries and instructions, invoke a controlled supported hook, then call the configured MCP server through a client.
Interrupt a multi-file application and check actual partial outcomes and safe retry against current digests.

Start terminal, web and both with an authorized workspace and controlled public client adapters.
Probe HTTP during foreground terminal interaction; observe a distinct background thread and exactly one multiplexer and graph authority.
Check missing client, denied workspace, occupied port and unavailable authority before accepting traffic.
Generate 2,000 numbered records with seeded concurrent writers; check sequence continuity or explicitly recorded gaps after rotation.
Use a 4 KiB test rotation bound and two retained files; memory and retained bytes remain within declared limits.
Inject credentials into a controlled message and require redaction in every stored and projected record.
Create two authenticated tenants in the same workspace and interleave distinct secret-free canary records into the host sink.
Exercise both permitted delivery modes: tenant-exclusive projection descriptor and authenticated filtered stream/reference.
Each tenant receives its own canaries and zero bytes, metadata or gap information identifying the other tenant's activity.
Refuse a descriptor to the shared sink even when records contain tenant tags.
Swap tenant references, forge workspace claims and replay another tenant's cursor; require refusal before returning any bytes.
Repeat across rotation, reconnect, expiry and revocation. Never reuse an old tenant binding for a new session.
If shared filesystem ownership cannot isolate a projection, descriptor mode refuses while the authenticated filtered path remains required.
Retain the different-workspace denial case. No diagnostic bytes appear on MCP stdout.
Restart the host, observe a new instance identity, and check bounded shutdown without stopping reused services.

For both MCP transports, initialize a real client, compare the six tools and invoke an admitted and denied operation.
Keep original R023 fallback, ranking and fleet-call tests in addition to this transport check.
Unified terminal rendering requires the real terminal-client consumer; controlled adapters prove only the Arbora handoff.
The proposed served scenarios have not been run and establish no runtime delivery by themselves.

## Owner-bound capability acceptance (ARBORA-HOST-R029–R031)

- `tests/api/test_agent_browser_ops.py::test_native_desktop_actions_require_verified_grant_without_focus_capture`: exercise composed `pipeline.invoke` and `BoundOperationRuntime.dispatch`. Assert grant/tenant admission. Assert the returned outcome retains the request id. Assert no cursor capture or focus change. Missing, revoked, or cross-tenant grants must cause zero provider calls.
- `tests/api/test_agent_browser_ops.py::test_visual_state_is_run_source_and_tenant_bound`: exercise composed dispatch across multiple steps. Assert the same run carries source/frame/revision identity. Assert expiry or source change invalidates the state. Stale or cross-tenant state must be refused before dispatch.
- `tests/mcp_server/test_composition.py::test_coding_agent_flow_uses_owner_ports_and_sandbox`: exercise selected executable discovery, AU delivery of the Medulla-selected transformation, sandboxed WebUI rendering, and refusal if an owner port is missing. These tests are proposed; none has run.

## Planned authenticated terminal log acceptance

These cases extend ARBORA-HOST-R009.5, R009.6 and R010.7 with TUIG-RUNTIME-R002.2 through R002.6. These cases are written; the owner runs them.

- `tests/agent_host/test_terminal_host_served.py::test_effective_log_preference_is_authenticated`: serve the real host app with `HostLogAccess`. Check the strict effective web_logs value and host, workspace, tenant, principal, session, generation and expiry bindings. Change each binding independently. Missing, altered or expired bindings yield zero HostLogReader.read calls and zero delivered records.
- `tests/agent_host/test_terminal_host_served.py::test_terminal_log_mode_preference_matrix`: use terminal, web and both with true and false preferences. Only terminal/both with true show a correlated HTTP log during agent interaction. False, absent preference, missing reader and all web cases produce zero TUI reads. Check HTTP serving, the required redacted sink and agent interaction remain available where their interfaces are selected.
- `tests/agent_host/test_terminal_host_served.py::test_terminal_log_handoff_preserves_scope_and_lifecycle`: two tenants share a workspace. Use the served host app to prove tenant-local records, reconnect authorization and denial clearing. Rotation gaps and bounded cancellation stay with `tests/agent_host/test_log_access.py`.

Missing receipt fields or public consumer exports block positive served acceptance. Helper success or a log file alone cannot satisfy it. Record both revisions and the authenticated handoff identity; never credentials.

## Additional owner requirements

- `ARBORA-HOST-R023.3`: Future tests cover acceptance and refusals in requirements.md. Tests have not run.
- `ARBORA-HOST-R008.6`: Future tests cover acceptance and refusals in requirements.md. Tests have not run.
- `ARBORA-HOST-R009.10`: Future tests cover acceptance and refusals in requirements.md. Tests have not run.
- `ARBORA-HOST-R010.8`: Future tests cover acceptance and refusals in requirements.md. Tests have not run.
- `ARBORA-HOST-R033`: Unit tests drive the action policy and the served engine with recording doubles. They prove a create never reaches `AddNode`, including an add-only binding with an existing answered inbox record: capability detection refuses it and a direct create leaves the record and write count unchanged. These helper tests do not qualify older-store onboarding.
- `ARBORA-HOST-R033.1`: `tests/test_persisted_shapes.py::test_the_one_action_decision_writer_stores_the_label` and `::test_served_engine_writes_build_their_body_from_the_label_model`.
- `ARBORA-HOST-R033.2`: `tests/test_data_migrations.py`. The native tests run the engine of the installed medulla package.
- `ARBORA-HOST-R033.3`: `tests/test_persisted_shapes.py::test_every_covered_writer_shape_has_its_migration`, `::test_migration_ids_are_unique_and_ordered` and `::test_the_label_model_is_part_of_the_shape`.

## Unsupported interface refusal

`ARBORA-HOST-R010.9` binds to tests/agent_host/test_interface_refusal.py.
Sentinels reject workspace initialization, both graph builders and listener calls.
Cover provided graphs, workspace construction, tag construction and defaults.
Reject enabled options and malformed booleans. Preserve omitted and false options.
These checks do not prove authorized host logs or terminal startup.

- `ARBORA-HOST-R009.7`: Exercise the real host routes with controlled session, grant and record owners over loopback HTTP. Check tenant/session isolation, denial, revocation during a read, expiry and record bounds. No deployed grant configuration is claimed.

- `ARBORA-HOST-R009.8`: Mounted terminal checks await observed log and refusal states with a finite deadline.
  A delayed real HTTP reader exercises scheduling beyond the old fixed sleep.
  Revocation still clears previously shown records.

- `ARBORA-HOST-R009.8`: Use real temporary files and loopback HTTP to test private projections, redaction, rotation, unsafe links and disabled viewing. Keep deployed policy and restart replay pending.

- R009.8.2.2: Real retained-file restart through HTTP version two preserves
  source generation, sequence, request, timestamp and severity. Version one
  remains unchanged. Unsupported versions and malformed metadata refuse.

- R009.8.2.2.1: Run all four cases in `tests/agent_host/test_log_sink_terminal_lifecycle.py`
  against the installed `tuig==2.3.6` native wheel. Check the installed binary
  against its distribution record. Drive the real terminal through a PTY and
  inspect rendered cells. Keep the 0/0.6-second read delays and 0/0.04-second
  sink-write delays. Pause the consumer while rotating retained files, then
  resume its original cursor. Revocation and retention gaps clear old text and
  do not trigger renewed admission. Missing native tooling fails required Linux
  acceptance. Other platforms and deployed grant owners remain unqualified.
- R009.8.2.2.2: The served HTTP half and the Overstory browser leg (`OVERSTORY-APPS-R054`) both exist. Installed-deployment grant issuance stays unqualified.

The R010.7.2.3 launcher attachment accepts an explicit borrowed runtime bundle.
It rejects conflicting legacy resource arguments and absent admission before
owner calls. Actual create_agent_server revalidates the exact bundle through
check_runtime. Changed owner bindings refuse. Successful admission still refuses
client startup while interface authority and lifecycle composition are unavailable.
These controlled tests establish no native or served-client qualification.

## R010.7.2.4 ASGI readiness

`tests/agent_host/test_runtime_lifespan.py` uses real ASGI lifespan handling with
controlled existing owners. It tests expiry, revocation, changed revisions,
resource replacement, cancellation and borrowed ownership. Missing runtime facts
refuse before readiness. These fixtures grant no deployed access and do not
qualify native session evidence, continuous request authorization or UI launch.

## Bounded RunEvent JSON

`tests/test_run_event_payloads.py` binds ARBORA-HOST-R001.2.1 and ARBORA-A2A-R001.
Maximum ASCII, BMP, control, quote and astral-Unicode replies round-trip through
the actual sink and reply projection for completed/stopped runs.
The event mapping stays unchanged. Exactly 1 MiB of serialized JSON is accepted.
One byte more becomes a bounded payload-error record retaining event identity and type.
Serialization failures emit no private values. Task reads return typed unavailable
reply metadata while preserving native completion status.
A larger-than-65,536-character output remains intact in the stored event when it
fits. It never appears as a falsely complete artifact. Failed-run partial output
and malformed legacy records are not exposed or repaired. These bounded fixture
checks do not substitute for native-engine restart acceptance.

- `ARBORA-HOST-R001.2.1.1`: `tests/mcp_server/test_task_plan.py` exercises the
  shared HostedInvocation method with controlled EG transport: scope and PDP
  refusal, post-response revocation, principal mismatch, immutable host caps,
  caller authority rejection and unavailable dependency contracts. These tests
  do not qualify native EG publication or rolling runtime execution.


### ARBORA-HOST-R001.2.1.2: executable-plan admission prerequisites

These are pending producer/consumer acceptance requirements, not passing tests:
- Repeating the same admitted plan and run returns the same durable attachment;
  a conflicting plan for that run refuses without changing canonical content.
- Stale, expired or foreign worker/epoch/token, owner, tenant or graph refuses
  before plan persistence or AU execution. Recheck current caller authority.
- A persistence failure starts no AU task. Success stores the full canonical
  tasks, dependencies, output, limits and plan/policy digests atomically.
- Close and reopen the real engine store; authorized readback returns the same
  canonical plan and binding. Revoked or foreign callers cannot read it.
- Enter through the registered run-decision provider. Planner requests consume
  the operator's run budget; only successfully attached canonical content maps
  to AU DependencyPlan. No task starts before successful attachment.
- Preserve default single-step behavior without the operator capability;
  explicit dependency requests refuse rather than silently run serially.

Controlled runtime composition evidence now lives in
`tests/mcp_server/test_task_plan_runtime.py`. The registered run-decision provider consumes a zero-tool model proposal and evaluates it through the shared HostedInvocation. It publishes both canonical plan and host-bounded proposal with the private native fence. It reads canonical content back and runs through AU's DependencyPlan loop. Publication failure, mismatched readback, exhausted
planner budget and host fields from the model refuse before task dispatch.
These checks use a real model adapter and AU runtime with controlled EG transport. They do not replace real-engine restart and fence acceptance.
Planner usage is included in Arbora's execution result and deducted from AU's
remaining limits. AU terminal RunEvents still report execution-only usage until
AU offers an initial-usage reporting input.


`tests/mcp_server/test_task_plan_settings.py` validates the normal settings
composition path, default-disabled behavior and malformed settings refusal
before process authority. The current-plan reader accepts the generated
`task_plan` field but does not project it publicly. Shared receipt verification
passes raw caller identity to EG, which owns identity hashing. An existing
attached plan refuses retry rather than replaying a later scaffold as the
original publication; original receipt recovery is still pending.

## Temporary request-loop ownership

ARBORA-HOST-R001.2.3 binds `tests/test_epistemic_loop_lifecycle.py`.
The tests require temporary clients to close before their loop exits.
They preserve the serving reader across repeated requests and enforce tenant isolation.
Failed requests, cancellation during cleanup and repeated close keep deterministic outcomes.
A cleanup failure remains visible after the remaining clients close.

## Unique action-decision audit refusal

For `ARBORA-HOST-R033`, the schema receipt tests force a fixed audit ID collision
and a write exception through the real action-policy owner. Neither may produce
an effect-authorizing receipt or call the schema publisher. The audit backend
records fixture operations only; no native persistence acceptance is claimed.

## Declared-module import fence

- `ARBORA-HOST-R007.2.69`: `tests/test_package_layout.py::test_arbora_imports_only_meristem_public_modules` parses every `.py` under `arbora/` and `tests/` and fails on any retired harness-package import or any `meristem` import outside `meristem.PUBLIC_HOST_MODULES`. `::test_fence_detects_planted_violation` proves it fails on a temporary module. Neither test exists yet and neither has run.

## Planned and unbound tests

Each row below has no test bound by a `spec` marker. `Existing` names a test in the tree that checks part of the row. `Planned` names a test that does not exist yet. A planned test is written before its row lands.

| Row | Test | State |
|---|---|---|
| `ARBORA-HOST-R005.2.1.3` | `tests/mcp_server/test_legacy_analyze_intent_mapping.py::test_similarity_action_resolves_to_engine_query_ops` | Existing, not yet bound |
| `ARBORA-HOST-R005.2.1.3` | `tests/mcp_server/test_legacy_analyze_intent_mapping.py::test_remaining_analyze_actions_mapped` | Planned, not yet written |
| `ARBORA-HOST-R005.2.2` | `tests/mcp_server/test_legacy_action_parity.py::test_family_configure_mapped_and_resolvable` | Planned, not yet written |
| `ARBORA-HOST-R005.2.3.2` | `tests/mcp_server/test_legacy_ingest_writeback_mapping.py::test_ingest_submission_actions_resolve_in_the_registry` | Existing, not yet bound |
| `ARBORA-HOST-R005.2.3.2` | `tests/mcp_server/test_legacy_ingest_writeback_mapping.py::test_submission_actions_resolve` | Planned, not yet written |
| `ARBORA-HOST-R005.2.3.3` | `tests/mcp_server/test_legacy_action_parity.py::test_corpus_mapped` | Planned, not yet written |
| `ARBORA-HOST-R005.2.3.4` | `tests/mcp_server/test_legacy_ingest_writeback_mapping.py::test_job_actions_resolve_in_the_registry` | Existing, not yet bound |
| `ARBORA-HOST-R005.2.3.4` | `tests/mcp_server/test_legacy_ingest_writeback_mapping.py::test_job_actions_resolve` | Planned, not yet written |
| `ARBORA-HOST-R005.2.3.5` | `tests/mcp_server/test_legacy_action_parity.py::test_rebuild_and_observe_mapped` | Planned, not yet written |
| `ARBORA-HOST-R005.2.3.6` | `tests/mcp_server/test_legacy_action_parity.py::test_materialize_actions_mapped` | Planned, not yet written |
| `ARBORA-HOST-R005.2.3.7` | `tests/mcp_server/test_legacy_action_parity.py::test_reflect_and_toolkit_mapped` | Planned, not yet written |
| `ARBORA-HOST-R005.2.3.8` | `tests/mcp_server/test_legacy_action_parity.py::test_family_ingest_mapped_and_resolvable` | Planned, not yet written |
| `ARBORA-HOST-R005.2.4` | `tests/mcp_server/test_legacy_action_parity.py::test_family_query_memory_mapped_and_resolvable` | Planned, not yet written |
| `ARBORA-HOST-R005.2.5` | `tests/mcp_server/test_legacy_action_parity.py::test_family_orchestrate_mapped_and_resolvable` | Planned, not yet written |
| `ARBORA-HOST-R005.2.6` | `tests/mcp_server/test_legacy_action_parity.py::test_family_mine_learn_mapped_and_resolvable` | Planned, not yet written |
| `ARBORA-HOST-R005.2.7` | `tests/mcp_server/test_legacy_action_parity.py::test_family_governance_ops_mapped_and_resolvable` | Planned, not yet written |
| `ARBORA-HOST-R005.2.8` | `tests/mcp_server/test_legacy_action_parity.py::test_every_action_gives_its_result_through_the_operation` | planned |
| `ARBORA-HOST-R005.2.9` | `tests/mcp_server/test_legacy_action_served.py::test_mapped_and_retired_actions_over_mcp` | Planned, not yet written |
| `ARBORA-HOST-R006.1` | `tests/architecture/test_fleet_sole_multiplexer.py::test_no_multiplexer_class_is_defined_outside_arbora_fleet` | Existing, not yet bound |
| `ARBORA-HOST-R006.1` | `tests/test_package_layout.py::test_serving_packages_do_not_import_legacy_au_multiplexer` | Existing, not yet bound |
| `ARBORA-HOST-R006.2` | `tests/mcp_server/test_transport_served.py::test_stdio_and_http_initialize_and_call_one_op` | Planned, not yet written |
| `ARBORA-HOST-R007.1` | `tests/test_package_layout.py::test_forbidden_import_census_matches_owner_map` | Planned, not yet written |
| `ARBORA-HOST-R007.2.1` | `tests/a2a/test_authority.py::test_router_routes_to_the_named_or_the_default_agent` | Existing, not yet bound |
| `ARBORA-HOST-R007.2.2` | `tests/a2a/test_authority.py::test_router_routes_to_the_named_or_the_default_agent` | Existing, not yet bound |
| `ARBORA-HOST-R007.2.3` | `tests/access/test_service_imports.py::test_service_imports_no_agent_runtime_module` | Planned, not yet written |
| `ARBORA-HOST-R007.2.55` | `tests/mcp_server/test_browser_composition.py::test_packaged_console_injects_exact_identity_factory` | Existing, not yet bound |
| `ARBORA-HOST-R007.2.68` | `tests/mcp_server/test_composition.py::test_webui_co_service_uses_arbora_host` | Existing, not yet bound |
| `ARBORA-HOST-R007.2.70` | `tests/test_package_layout.py::test_no_retired_harness_import_remains` | Planned, not yet written |
| `ARBORA-HOST-R008.1006` | `tests/observability/test_correlation.py::test_inject_carries_one_correlation_id_and_the_identity` | Existing, not yet bound |
| `ARBORA-HOST-R008.1006` | `tests/ecosystem/test_hook_installer.py::test_install_merges_existing_settings_and_uninstall_removes_the_hooks` | Existing, not yet bound |
| `ARBORA-HOST-R008.1006` | `tests/ingest/test_source_catalog.py::test_catalogue_without_registry_lists_providers_as_unavailable` | Existing, not yet bound |
| `ARBORA-HOST-R009.2` | `tests/agent_host/test_create_agent_server.py::test_terminal_mode_serves_http_in_distinct_thread` | Planned, not yet written |
| `ARBORA-HOST-R009.3` | `tests/agent_host/test_log_sink.py::test_real_http_request_reaches_production_sink_and_authorized_read` | Exists |
| `ARBORA-HOST-R009.6` | `tests/agent_host/test_terminal_host_served.py::test_combined_mode_serves_http_and_scoped_logs` | Planned, not yet written |
| `ARBORA-HOST-R009.8.2.2.2` | `tests/agent_host/test_overstory_logs_served.py::test_retention_gap_clears_protected_content` | Served HTTP half written |
| `ARBORA-HOST-R009.8.2.2.2` | `tests/agent_host/test_overstory_logs_served.py::test_browser_session_reads_logs_with_csrf_and_loses_them_on_revocation` | Served HTTP: cookie with CSRF reads, cookie without CSRF or origin refused, revoked grant refused |
| `ARBORA-HOST-R009.8.2.2.2` | `overstory:e2e/host-log-view.browser.ts::retention_gap_clears_protected_content` | Browser leg, consumer row `OVERSTORY-APPS-R054` |
| `ARBORA-HOST-R010.2` | `tests/test_environment_manifest.py::test_census_matches_declarations_and_dynamic_read_refuses`, plus `tests/test_environment_reads.py::test_platform_discovery_is_scanned_once_per_process_not_per_read` | Planned, not yet written |
| `ARBORA-HOST-R010.3` | `tests/mcp_server/test_launch_configuration_served.py::test_refusals_start_nothing` | Planned, not yet written |
| `ARBORA-HOST-R010.4` | `tests/test_environment_manifest.py::test_disabled_component_needs_no_credential` | Planned, not yet written |
| `ARBORA-HOST-R010.5` | `tests/test_environment_manifest.py::test_documented_examples_cover_manifest` | Planned, not yet written |
| `ARBORA-HOST-R010.6` | `tests/mcp_server/test_launch_configuration_served.py::test_valid_and_invalid_launch_after_restart` | Planned, not yet written |
| `ARBORA-HOST-R023.2` | `tests/api/test_mcp_parity.py::test_transport_parity_and_unauthorized_refusal` | Planned, not yet written |
| `ARBORA-HOST-R009.9` | `tests/deployment/test_doctor_a2a.py::test_a2a_persistence_pass_and_both_failures` | Planned, not yet written |
| `ARBORA-HOST-R028` | `tests/test_dependency_manifest.py::test_meristem_api_export_modules_import` | Planned, not yet written |
| `ARBORA-HOST-R030` | `tests/api/test_agent_browser_ops.py::test_visual_state_is_run_source_and_tenant_bound` | Planned, not yet written |

## Row-to-test bindings

Each row below has no bound `Spec:` trailer yet; the table names the proving test. A test marked planned does not exist yet.

| Row | Test | State |
|---|---|---|
| `ARBORA-HOST-R001.9.2` | `tests/deployment/test_tiny_profile_served_graph.py::test_tiny_profile_writes_and_reads_one_node` | Written, owner-run |
| `ARBORA-HOST-R002` | `tests/architecture/test_engine_client_surface.py::test_every_imported_client_symbol_exists` | Planned, not yet written |
| `ARBORA-HOST-R007.2.4` | `arbora/agent_host/__init__.py::start_agent_server` | Planned, not yet written |
| `ARBORA-HOST-R007.2.4` | `tests/agent_host/test_start_admission.py::test_start_admits_and_runs_graph` | Planned, not yet written |
| `ARBORA-HOST-R007.2.24` | `tests/deployment/test_doctor.py::test_python_env_reports_meristem_version` | Planned, not yet written |
| `ARBORA-HOST-R007.2.24` | `tests/deployment/test_doctor.py::test_python_env_fails_when_meristem_absent` | Planned, not yet written |
| `ARBORA-HOST-R007.2.35` | `arbora/fleet/multiplexer.py::MCPMultiplexer` | Planned, not yet written |
| `ARBORA-HOST-R007.2.35` | `tests/fleet/test_child_policy_group.py::test_policies_load_from_arbora_group` | Planned, not yet written |
| `ARBORA-HOST-R007.2.38` | `arbora/gateway/config.py::layout_path` | Planned, not yet written |
| `ARBORA-HOST-R007.2.38` | `tests/core/test_settings_data_dir.py::test_data_dir_env_override_and_default` | Planned, not yet written |
| `ARBORA-HOST-R007.2.38` | `tests/gateway/test_config.py::test_layout_path_under_data_dir` | Planned, not yet written |
| `ARBORA-HOST-R007.2.39` | `tests/gateway/test_daemon.py::test_daemon_has_no_local_task_queue_purge` | Planned, not yet written |
| `ARBORA-HOST-R007.2.54` | `arbora/mcp_server/runtime.py::_emit_native_intent_event` | Exists |
| `ARBORA-HOST-R007.2.54` | `tests/mcp_server/test_arbora_015_served_fixes.py::test_native_intent_event_emitted` | Planned, not yet written |
| `ARBORA-HOST-R007.2.63` | `arbora/messaging/registry.py::discover_backends` | Planned, not yet written |
| `ARBORA-HOST-R007.2.63` | `tests/messaging/test_registry.py::test_backends_discovered_from_arbora_group` | Planned, not yet written |
| `ARBORA-HOST-R009.4.2` | `arbora/agent_host/__init__.py::create_agent_server` | Exists |
| `ARBORA-HOST-R009.4.2` | `tests/agent_host/test_log_sink_terminal_lifecycle.py::test_terminal_exit_stops_owned_thread_and_keeps_reused_services` | Planned, not yet written |
| `ARBORA-HOST-R008.1000` | `arbora/mcp_server/server.py::mcp_server` | Exists |
| `ARBORA-HOST-R008.1000` | `arbora/host_bindings.py::bind_messaging_ports` | Exists |
| `ARBORA-HOST-R008.1000` | `tests/test_host_bindings.py::test_the_ports_of_the_channels_are_bound` | Exists |
| `ARBORA-HOST-R008.1001` | `arbora/host_bindings.py::SendDecision` | Exists |
| `ARBORA-HOST-R008.1001` | `tests/test_host_bindings.py::test_send_gate_admits_only_a_session_with_a_send_scope` | Exists |
| `ARBORA-HOST-R008.1002` | `arbora/unique_records.py::create_record` | Exists |
| `ARBORA-HOST-R008.1002` | `tests/test_host_bindings.py::test_outbound_mirror_records_one_node_per_message` | Exists |
| `ARBORA-HOST-R008.1003` | `arbora/mcp_server/server.py::mcp_server` | Exists |
| `ARBORA-HOST-R008.1003` | `tests/test_host_bindings.py::test_the_ports_of_the_channels_are_bound` | Exists |
| `ARBORA-HOST-R008.1004` | `tests/observability/test_runtime_health.py::test_unbound_mandatory_probes_make_the_process_not_ready` | Exists |
| `ARBORA-HOST-R008.1007` | `tests/observability/test_runtime_health.py::test_a_failing_probe_is_unhealthy_with_its_reason` | Exists |
| `ARBORA-HOST-R008.1007.1` | `tests/observability/test_runtime_health.py::test_the_health_collection_wall_is_the_slowest_probe_not_the_sum`, plus `::test_a_collection_past_the_route_wall_reports_itself_unhealthy` and `::test_the_readiness_route_answers_within_its_wall_bound`, plus `tests/gateway/test_dashboard_api.py::test_health_answers_within_its_wall_bound` | Exists |
| `ARBORA-HOST-R008.1008` | `tests/deployment/test_guards.py::test_json_reader_rejects_duplicate_keys` | Exists |
| `ARBORA-HOST-R008.1009` | `tests/observability/test_telemetry.py::test_the_configured_langfuse_pair_signs_the_export_in`, `tests/observability/test_telemetry.py::test_an_explicit_header_wins_over_the_configured_pair`, `tests/observability/test_telemetry.py::test_a_refused_export_is_reported_once_and_counted` | Exists |
| `ARBORA-HOST-R001.2.5` | `arbora/agent_runs.py::bind_run_ports` | Exists |
| `ARBORA-HOST-R001.2.5` | `tests/pin_lag/test_host_ports_served.py::test_engine_decision_seam_reaches_the_engine_as_the_run_principal` | Exists |
| `ARBORA-HOST-R001.2.6` | `arbora/epistemic.py::EpistemicClientPool` | Exists |
| `ARBORA-HOST-R001.2.6` | `tests/test_served_operation_api.py::test_two_running_loops_each_drive_their_own_engine_client` | Exists |
| `ARBORA-HOST-R001.2.6` | `tests/test_epistemic_loop_lifecycle.py::test_a_foreign_running_loop_connects_its_own_client_without_displacing_the_owner` | Exists |
| `ARBORA-HOST-R001.2.7` | `arbora/epistemic.py::run_blocking` | Exists |
| `ARBORA-HOST-R001.2.7` | `tests/test_epistemic_loop_lifecycle.py::test_a_bridged_engine_error_is_not_chained_onto_the_loop_probe` | Exists |
| `ARBORA-HOST-R007.3` | `tests/observability/test_gateway_metrics.py::test_no_series_uses_the_retired_prefix` | Planned, not yet written |
| `ARBORA-HOST-R007.3` | `tests/gateway/test_rate_limit.py::test_rate_limit_counter_renamed` | Planned, not yet written |
| `ARBORA-HOST-R034` | `arbora/host/specialists.py::install_package` | Exists |
| `ARBORA-HOST-R034` | `tests/mcp_server/test_specialist_install.py::test_install_swaps_marker_atomically_and_registers_nodes` | Exists |
| `ARBORA-HOST-R035` | `arbora/mcp_server/harness_ports.py::build_host_ports` | Exists |
| `ARBORA-HOST-R035` | `tests/test_harness_cycle_host.py::test_completed_run_drives_one_tick_and_probes_drive_none` | Exists |
| `ARBORA-HOST-R036` | `arbora/agent_runs.py::AgentRunPort` | Planned, not yet written |
| `ARBORA-HOST-R036` | `tests/test_run_receipt_commit.py::test_terminal_commit_carries_run_trace_nodes` | Planned, not yet written |
| `ARBORA-HOST-R037` | `tests/test_connector_runner_composition.py::test_release_verification_has_no_lock_setting`, `tests/test_connector_runner_composition.py::test_the_verified_client_reaches_the_sdk_for_release_pins` |
| `ARBORA-HOST-R037.1` | `tests/fleet/test_release_record.py::test_onboarding_records_the_release_from_the_index_and_the_runner_accepts`, `tests/fleet/test_release_record.py::test_a_wheel_without_a_determinable_source_commit_is_never_recorded`, `tests/fleet/test_release_record.py::test_a_tampered_install_or_an_unrecorded_version_refuses` |
| `ARBORA-HOST-R037.2` | `tests/fleet/test_release_record.py::test_a_wheel_that_differs_from_the_index_digest_is_not_recorded`, `tests/fleet/test_release_record.py::test_an_unreachable_index_or_a_taken_version_is_reported_not_raised` |
| `ARBORA-HOST-R037.3` | `tests/fleet/test_release_gate.py::test_a_child_whose_installed_file_was_edited_is_refused_before_any_tool_call`, `tests/fleet/test_release_gate.py::test_a_child_started_through_the_launch_path_is_admitted_when_intact`, `tests/fleet/test_release_gate.py::test_a_child_installed_outside_arbora_has_no_pin_and_is_refused`, `tests/fleet/test_release_gate.py::test_onboarding_refuses_an_edited_install_before_it_reads_or_imports_a_pack`, `tests/architecture/test_release_gate_chokepoint.py::test_every_launch_path_passes_the_gate_or_names_its_cover` |
| `ARBORA-HOST-R037.7` | `tests/fleet/test_delivered_pack.py::test_the_status_names_both_owners_of_a_pack_that_does_not_fit`, `tests/fleet/test_fleet_servers_tools.py::test_a_server_says_why_its_release_is_not_recorded` |
| ARBORA-HOST-R038 | `tests/architecture/test_unit_layers.py::test_unit_imports_follow_layers_and_no_cycle_remains` (planned) | Package units form a layered, acyclic import graph. |
| ARBORA-HOST-R038 | `tests/architecture/test_unit_layers.py::test_every_unit_is_named_in_exactly_one_layer` | The coupling policy's layer table in `pyproject.toml` names every unit once and nothing else. |
| ARBORA-HOST-R038 | `tests/architecture/test_unit_layers.py::test_scan_reports_each_rule_with_its_location` | The scanner reports an upward import, a private reach, an unlayered unit and a cycle with their location, and passes a downward import. |
| ARBORA-HOST-R039 | `tests/mcp_server/test_host_context.py::test_two_host_contexts_share_no_module_state` | Runtime state is created at the composition root. |
| ARBORA-HOST-R038.1 | `tests/architecture/test_unit_layers.py::test_api_ops_import_no_subsystem` and `tests/api/test_operation_ports.py::test_registry_builds_from_fake_ports_and_serves_each_op_family` (L2). | The named conditions hold. |
| ARBORA-HOST-R038.2 | `tests/architecture/test_unit_layers.py::test_fleet_gateway_deployment_do_not_import_mcp_server` and `tests/fleet/test_multiplexer_arguments.py::test_multiplexer_uses_only_the_engine_it_was_given` (L2). | The named conditions hold. |
| ARBORA-HOST-R038.3 | `tests/architecture/test_unit_layers.py::test_a2a_browser_modality_do_not_import_mcp_server` and `tests/a2a/test_authority_uses_the_given_run_port.py::test_authority_never_default_constructs_a_run_port` (L2). | The named conditions hold. |
| ARBORA-HOST-R038.4 | `tests/architecture/test_unit_layers.py::test_runs_plans_work_items_and_services_import_no_host_or_subsystem` (L2). | The named conditions hold. |
| ARBORA-HOST-R038.5 | `tests/architecture/test_unit_layers.py::test_api_and_identity_import_no_subsystem_or_host` and `tests/api/test_mcp_surface_registration.py::test_six_verbs_register_from_mcp_server` (L2). | The named conditions hold. |
| ARBORA-HOST-R038.6 | `tests/core/test_task_plan_config.py::test_core_settings_load_without_importing_api_or_mcp_server` (L2). | The named conditions hold. |
| ARBORA-HOST-R038.7 | `tests/architecture/test_unit_layers.py::test_no_cycle_remains_between_units_of_one_layer` (L2). | The named conditions hold. |
| ARBORA-HOST-R038.8 | `tests/architecture/test_unit_layers.py::test_no_unit_imports_another_units_private_name` (L2). | The named conditions hold. |
| ARBORA-HOST-R038.9 | `tests/architecture/test_module_size.py::test_no_module_exceeds_the_line_bound` and `tests/fleet/test_multiplexer_collaborators.py::test_each_collaborator_is_built_without_a_multiplexer` (L2). | The named conditions hold. |
| ARBORA-HOST-R038.10 | `tests/architecture/test_module_size.py::test_no_module_exceeds_the_line_bound` (L2). | The named conditions hold. |
| ARBORA-HOST-R038.11 | `tests/architecture/test_module_size.py::test_no_module_exceeds_the_line_bound` (L2). | The named conditions hold. |
| ARBORA-HOST-R038.12 | `tests/architecture/test_unit_layers.py::test_unit_imports_follow_layers_and_no_cycle_remains` (L2). | The named conditions hold. |
| ARBORA-HOST-R039.1 | `tests/mcp_server/test_host_context.py::test_two_host_contexts_share_no_module_state` (L2). | The named conditions hold. |
| ARBORA-HOST-R039.2 | `tests/fleet/test_fleet_state.py::test_two_fleet_states_share_no_registry` (L2). | The named conditions hold. |
| ARBORA-HOST-R039.3 | `tests/access/test_policy_state.py::test_two_policy_states_do_not_share_a_cache` (L2). | The named conditions hold. |
| ARBORA-HOST-R039.4 | `tests/observability/test_observability_state.py::test_two_instances_keep_separate_health_windows_and_buffers` (L2). | The named conditions hold. |
| ARBORA-HOST-R039.4.1 | `tests/observability/test_observability_state.py::test_a_network_host_stores_the_window_as_its_own_service_write` (L2), `tests/observability/test_gateway_health_evidence_live_path.py::test_a_lost_window_is_counted_and_logged_once` (L1). | With no stdio session bound, the window reaches the engine as `MediaPut` with the scope `blob:write` only. Three lost windows count three and log one warning, also with a stored window in between. |
| ARBORA-HOST-R039.5 | `tests/mcp_server/test_host_caches.py::test_two_host_caches_register_independent_tool_tables` (L2). | The named conditions hold. |
| ARBORA-HOST-R039.6 | `tests/browser_control/test_browser_state.py::test_two_browser_states_own_separate_owner_loops` (L2). | The named conditions hold. |
| ARBORA-HOST-R039.7 | `tests/gateway/test_gateway_state.py::test_importing_the_gateway_creates_no_router_or_registry` (L2). | The named conditions hold. |
| ARBORA-HOST-R039.8 | `tests/mcp_server/test_engine_handles.py::test_two_engine_handles_hold_separate_pools` (L2). | The named conditions hold. |
| ARBORA-HOST-R039.9 | `tests/security/test_process_authority.py::test_two_authorities_hold_separate_sessions_and_stop_events` (L2). | The named conditions hold. |
| ARBORA-HOST-R039.10 | `tests/architecture/test_no_orphan_modules.py::test_no_host_lock_module` (L2). | The named conditions hold. |
| ARBORA-HOST-R039.11 | `tests/core/test_runtime_config.py::test_two_runtime_configs_do_not_share_state` (L2). | The named conditions hold. |
| ARBORA-HOST-R039.12 | `tests/architecture/test_no_suppressions.py::test_no_noqa_ble001_type_ignore_or_pragma_no_cover_remains` (L2). | The named conditions hold. |
| ARBORA-HOST-R039.13 | `tests/mcp_server/test_host_context.py::test_import_of_every_unit_creates_no_mutable_module_state` (L2). | The named conditions hold. |
| ARBORA-HOST-R040 | Rollup closes when `.1` to `.4` pass. Root test: `tests/test_dependency_floors.py::test_pins_match_the_adopted_releases` (L2). | The named conditions hold. |
| ARBORA-HOST-R040.1 | `tests/test_dependency_floors.py::test_no_agent_utilities_reference_remains` and `tests/test_dependency_floors.py::test_pins_match_the_adopted_releases` (L2). | The named conditions hold. |
| ARBORA-HOST-R040.2 | `tests/mcp_server/test_harness_ports.py::test_every_run_entry_point_receives_the_host_ports` and `tests/mcp_server/test_harness_ports.py::test_no_register_call_remains` (L2). | The named conditions hold. |
| ARBORA-HOST-R040.3 | `tests/test_dependency_floors.py::test_every_scion_sdk_import_resolves_on_the_pinned_release` (L2). | The named conditions hold. |
| ARBORA-HOST-R040.4 | `scripts/wheel_boot_check.py::main` through `tests/test_wheel_boot_check.py::test_boot_check_calls_doctor_find_and_status` (L3). | The named conditions hold. |
| ARBORA-HOST-R041.1 | `tests/control_plane/test_migration_state_machines.py::test_plan_legal_edge_succeeds`, `::test_plan_every_illegal_pair_is_refused_and_the_plan_is_unchanged`, `::test_only_the_transition_functions_write_the_migration_state_fields` and `tests/ontology/test_migration_machines_description.py::test_machine_matches_its_ontology_description` (L1). | The named conditions hold. |
| ARBORA-HOST-R041.2 | `tests/control_plane/test_webui_state_machines.py::test_identity_legal_edge_succeeds`, `::test_identity_every_illegal_pair_is_refused_and_unchanged`, `::test_repository_refuses_a_replacement_along_an_unlisted_edge` and `tests/ontology/test_webui_machines_description.py::test_machine_matches_its_ontology_description` (L1). | The named conditions hold. |
| ARBORA-HOST-R042 | `tests/mcp_server/test_host_start_order.py::test_background_services_start_after_process_startup_and_share_the_client` and `tests/mcp_server/test_host_start_order.py::test_a_host_with_no_background_service_returns_none` (L1). | The background services start after the process start-up has ended, and both use the pool. |
| ARBORA-HOST-R042.1 | `tests/mcp_server/test_shared_modules.py` (unit) and `tests/test_real_boot_shared_modules.py` (real start). | Two threads that would lock each other out in one package do so without the early load and not with it. |
| ARBORA-HOST-R051 | `tests/mcp_server/test_startup_publications.py` and `tests/test_served_notices_composition.py::test_the_start_that_arbora_waits_for_publishes_nothing` (unit). | The blocking start publishes nothing; a failed publication is visible, counted and tried again; its readers say that it is not ready yet. |
| ARBORA-HOST-R051.1 | `tests/observability/test_start_machine.py` (unit). | Every pair of state and event moves as the table says or is refused with its code; the state decides what is served; a publication that ends beside the last answer is not lost. |
| ARBORA-HOST-R051.2 | `tests/mcp_server/test_content_start.py` (unit, in-process client). | Every pair of state and event moves or is refused; each kind of request waits and gets everything; many at once hand over once; a bound and an unreadable package have their own refusals; tools always run. |
| ARBORA-HOST-R051.3 | `tests/api/test_tenant_seed_machine.py` and `tests/mcp_server/test_host_start_order.py` (unit). | A reader waits for a seed on another loop; the wait ends; without the seed no plan is confirmed and no rule is changed; a rule of the engine still counts; the background services start after the start-up. |
| ARBORA-HOST-R010.10 | `tests/test_environment_manifest.py` and `tests/core/test_prepared.py` (unit). | Every difference is settled by name; a wrong value of a library is named and stops nothing; a prepared file counts only whole and for its versions. |
| ARBORA-HOST-R052 | The tests of `.1`. | The health report names the cores that arbora may use. |
| ARBORA-HOST-R052.1 | `tests/core/test_compute_capacity.py` (unit). | The smaller limit counts, a changed quota is seen, an unreadable one is one core. |
| ARBORA-HOST-R052.2 | n/a: a rule for a design. | The numbers are in `research.md`. |
| ARBORA-HOST-R052.3 | n/a while no worker exists. | Planned with the first worker. |
| ARBORA-HOST-R052.4 | Planned with the design that the security review accepts. | No conversation runs in a worker before the review. |
| ARBORA-HOST-R053 | `tests/scenarios/test_use_cases.py` (L5). | A small request is answered at once while the agents of all use cases work. |
| ARBORA-HOST-R053.1 | `tests/api/test_find_without_waiting.py` (L2). | A search holds up nobody; its answer has the full descriptions; several askers cause one build. |
| ARBORA-HOST-R053.2 | `tests/api/test_find_without_waiting.py` (L2). | The first model request imports nothing more; the start waits for the library and survives one that fails. |
| ARBORA-HOST-R053.3 | `tests/observability/test_start_machine.py` (L1). | The collector no longer searches what the start built once the start is complete. |
| ARBORA-HOST-R053.4 | `tests/fleet/test_model_client.py` (L2). | Two models share one client and read no certificates; another loop gets its own client. |
| ARBORA-HOST-R053.5 | `tests/fleet/test_equal_records.py` (L2). | A check of an equal record makes no new catalogue; a server that another process switched off, changed or deleted between two checks of one open approval is refused at the second. |
| ARBORA-HOST-R053.6 | `tests/core/test_engine_loop.py` (L1), `tests/core/test_engine_loop_real_engine.py` (L4). | Every edge of the states; a hanging request holds up nobody; a cancelled request's answer reaches nobody; a call from inside the loop is refused; two persons take turns on one connection and one loses a right; two tenants never share one; a restarted engine is found; a lost answer is not sent again. |
| ARBORA-HOST-R053.7 | `tests/a2a/test_library_reads.py` (L2). | One read for each digest; a withdrawn part is refused; another tenant reads for itself; a text that does not fit its digest is not kept; the size limit holds. |
| ARBORA-HOST-R053.8 | `tests/api/test_approvals_one_list.py` (L2). | One question for each rule and run in one list; the next list asks again; a decision always asks. |
| ARBORA-HOST-R053.9 | `tests/a2a/test_team_coordination_served.py` (L2). | A run whose channel is down writes its whole team in one change; a run with its channel asks no team question and leaves no team node. |
| ARBORA-HOST-R055 | `tests/architecture/test_service_calls_exist.py::test_each_call_on_a_port_of_the_services_has_a_target` (L2), and `test_the_reader_sees_a_call_without_a_target` in the same file. | No call on a port lacks its target, and the reader reports a name that the class does not have. |
| ARBORA-HOST-R056 | `tests/observability/test_loop_rounds.py::test_a_loop_that_stopped_is_named` (L2, planned). | A loop that ends its rounds is named. |

## Door-origin hosted pages (ARBORA-HOST-R043, R043.1)

| Row | Test |
|---|---|
| `ARBORA-HOST-R043` | Test: `tests/webui_host/test_hosted_pages.py::test_door_serves_installed_app_pages_at_its_origin` (planned). A fake web application declares `/apps/city` and `/apps/markets`; both answer `200` from the door origin with the frame-ancestors policy, `/apps/evidence` answers `404` `NOT_FOUND`, and with the extra absent every prefix answers `404`. A planted door route under `/apps/` refuses start. |
| `ARBORA-HOST-R044` | Test: `tests/test_agent_runs.py::test_a_named_run_plan_is_the_engine_decision` (planned). A fake engine answers a named plan; the run plan carries its instructions and tool names unchanged; an unknown name surfaces RUN_PLAN_UNKNOWN and never the default plan; an unnamed request keeps the default plan. |
| `ARBORA-HOST-R043.1` | Test: `tests/api/test_hosted_surfaces_ops.py::test_surfaces_list_names_only_served_pages` (planned). The list names `city` and `markets` with door-origin URLs and omits `evidence`; with no public base URL it refuses `UNAVAILABLE`. |

## Failure modes

| Row | Invalid input | Missing dependency | Concurrency or race | Partial failure | Retry and idempotency | Timeout or limit | Authz boundary | Upgrade, migration, rollback |
|---|---|---|---|---|---|---|---|---|
| `ARBORA-HOST-R005.2.8` | ARBORA-HOST-R005.2.8 (an action that the table lacks fails the gate) | ARBORA-HOST-R005.2.8 (an engine that does not answer fails the call test) | n/a: the gate reads fixed files | ARBORA-HOST-R005.2.8 (a write of a test is checked in the engine) | n/a: each action is called once | ARBORA-HOST-R005.2.8 (each call has the time limit of the suite) | ARBORA-HOST-R005.2.8 (a call without the right is refused as in any operation) | n/a: no stored form changes |
| `ARBORA-HOST-R039.3` | n/a: the state is built by the host and takes no request | ARBORA-HOST-R039.3 (with no bound approval check nothing is held for approval and no approval counts). | ARBORA-HOST-R039.3 (two policy states share no cache). | n/a: the state is built whole or the host does not start | n/a: nothing is retried | n/a: no deadline of its own | ARBORA-HOST-R039.3 (the bound check decides which approvals count). | n/a: nothing is stored |
| `ARBORA-HOST-R001.9.2` | n/a: the test passes the endpoint the host started | ARBORA-HOST-R001.9.1 | n/a: one boot per test | n/a: the round-trip is one write then one read | n/a: boot is not retried | n/a: the fixture boots within its deadline | ARBORA-HOST-R001.9.2 | n/a: the store is the test's temporary directory |
| `ARBORA-HOST-R008.1007.1` | n/a: probes take no input | ARBORA-HOST-R008.1007 | n/a: the pool submits before waiting | ARBORA-HOST-R008.1007.1 (an overshoot reports itself unhealthy with a named reason) | n/a: one collection per route hit | ARBORA-HOST-R008.1007.1 (the wall is the slowest bound plus headroom) | n/a: readiness is unattended by deployment | n/a: no stored state to migrate |
| `ARBORA-HOST-R039.4.1` | n/a: the window comes from the gateway's own trend | ARBORA-HOST-R039.4.1 (a lost window is counted and logged once) | n/a: one window at a time | n/a: one engine write | ARBORA-HOST-R039.4.1 (the idempotency key is the digest of the window) | n/a: the write runs beside the request | ARBORA-HOST-R039.4.1 (the write carries `blob:write` only) | n/a: no stored state to migrate |
| `ARBORA-HOST-R008.1009` | ARBORA-HOST-R008.1009 (half a key pair is refused) | ARBORA-HOST-R008.1009 (without the OpenTelemetry packages the export is off, with a warning) | n/a: one processor thread exports | ARBORA-HOST-R008.1009 (a refused batch is counted and dropped) | n/a: the batch processor owns no retry of its own | n/a: the exporter's own request limit applies | ARBORA-HOST-R008.1009 (the pair goes only to the origin of its own trace receiver) | ARBORA-HOST-R008.1009 (an explicit header keeps working) |
| `ARBORA-HOST-R010.2` | ARBORA-HOST-R010.2 (an undeclared read refuses) | ARBORA-HOST-R010.8 | n/a: discovery is once per process | n/a: the manifest is whole or the load refuses | n/a: reads are not cached across processes | n/a: the scan has no deadline | n/a: environment visibility is not an authz axis | ARBORA-HOST-R010.2 (a conflicting declaration refuses at load) |
| `ARBORA-HOST-R037.1` | ARBORA-HOST-R037.1 (a wheel whose METADATA names no valid `Commit` Project-URL refuses `RELEASE_SOURCE_UNKNOWN` and nothing is sent to the engine) | ARBORA-HOST-R037.1 (the package index is unreachable: the recorder reports `RELEASE_INDEX_UNAVAILABLE` and records nothing) | n/a: the gate admits one launch at a time per version and the write is create-only | ARBORA-HOST-R037.1 (index-before-record: an unindexed commit makes `RecordRelease` refuse `RELEASE_HEAD_UNKNOWN` and no record exists) | ARBORA-HOST-R037.1 (an identical replay of the same record succeeds and the next onboarding pass retries a refusal) | ARBORA-HOST-R037.2 (the 256 MiB download cap refuses an oversized wheel) | n/a: recording runs under the host's own session in the tenant graph and is not an authz surface of its own | n/a: records are create-only and immutable, so an older arbora reads the same engine records |
| `ARBORA-HOST-R043` | ARBORA-HOST-R043 | ARBORA-HOST-R043 | n/a: static pages | n/a: one response per request | n/a: cacheable reads | n/a: static pages | ARBORA-HOST-R043 | ARBORA-HOST-R043 |
| `ARBORA-HOST-R043.1` | n/a: the operation takes no params | ARBORA-HOST-R043.1 | n/a: read-only | n/a: read-only | n/a: read-only | n/a: at most three items | ARBORA-HOST-R043.1 | n/a: the list follows the installed build |
| `ARBORA-HOST-R044` | ARBORA-HOST-R044 (an unknown name refuses RUN_PLAN_UNKNOWN) | ARBORA-HOST-R044 (an unreachable engine fails the named run, never the default plan) | n/a: one decision per run | n/a: the plan is read before the run starts | n/a: a read; the answer names its revision | n/a: the engine client's request bound applies | MEDULLA-DECISION-ENGINE-R903 (the decision is scoped to the caller's tenant) | n/a: an unnamed request keeps the default plan |
| `ARBORA-HOST-R037.3` | ARBORA-HOST-R037.3 (a refused input leaves the record unchanged) | n/a: no new dependency | n/a: each read is one probe | n/a: a refused launch changes nothing | n/a: the next pass retries with bounded backoff | n/a: the probe has the multiplexer's own deadline | ARBORA-HOST-R037.3 (a connector without evidence is refused) | n/a: no migration |
| `ARBORA-HOST-R037.7` | ARBORA-HOST-R037.7 (the pack of another connector) | ARBORA-HOST-R037.7 (no registry is bound: nothing is noted) | n/a: one field for each server, and the last check counts | n/a: the field is no part of a write | ARBORA-HOST-R037.7 (a check that succeeds takes the field away) | ARBORA-HOST-R037.7 (at most 300 characters) | n/a: the field has the scope of the operation that shows it | n/a: nothing is stored |
| `ARBORA-HOST-R007.2.1` | n/a: the check takes no input | ARBORA-HOST-R007.2 (the census) | n/a: a static check | n/a: the check passes whole or fails | n/a: repeatable | n/a: no deadline of its own | n/a: no authority is exercised | n/a: no migration |
| `ARBORA-HOST-R045` | ARBORA-HOST-R045 (a principal outside the tenant is refused ACCESS_DENIED) | ARBORA-HOST-R045 (the engine's graph types are the reference) | n/a: graph creation is idempotent by name | n/a: creation is one engine call | n/a: a rerun finds the graph present | n/a: creation has the deadline of an engine call | ARBORA-HOST-R045 (the tenant owns the graph) | ARBORA-HOST-R045 (a graph created with another type stops the start) |
| `ARBORA-HOST-R048` | n/a: a signal has no input | ARBORA-HOST-R048 (an engine that is still starting is stopped too) | n/a: one main thread receives the signal | ARBORA-HOST-R048 (a stop in the middle of the start leaves no engine) | n/a: nothing is stored | ARBORA-HOST-R048 (the stop ends within the engine's own time) | n/a: only the host can send a signal | n/a: the server's own handler is unchanged |
| `ARBORA-HOST-R031.2` | ARBORA-HOST-R031.2 | n/a: covered by the dependency rows | ARBORA-HOST-R031.2 | n/a: the row reports the engine or connector answer unchanged | ARBORA-HOST-R031.2 | n/a: bounded by the limits of the row | ARBORA-HOST-R031.2 | n/a: no stored format of arbora changes |
| `ARBORA-HOST-R031.3` | ARBORA-HOST-R031.3 | n/a: covered by the dependency rows | ARBORA-HOST-R031.3 | n/a: the row reports the engine or connector answer unchanged | ARBORA-HOST-R031.3 | n/a: bounded by the limits of the row | ARBORA-HOST-R031.3 | n/a: no stored format of arbora changes |
| `ARBORA-HOST-R031.4` | ARBORA-HOST-R031.4 (a malformed count is unknown and is left out). | ARBORA-HOST-R031.4 (no usage block sends no token count, so the engine charges the full reservation). | n/a: one terminal commit for each run under its fence. | n/a: usage and outcome are one engine commit. | ARBORA-HOST-R031.4 (a replay sends the same usage under the same key). | n/a: the row adds no call and no wait. | ARBORA-HOST-R031.4 (the commit runs as the run principal). | n/a: the engine type already holds the optional counts. |
| `ARBORA-HOST-R001.8` | ARBORA-HOST-R001.8 (a served method without a client coroutine fails the gate) | ARBORA-HOST-R001.8 (an installed client without the class fails the gate) | n/a: the gate reads fixed code | n/a: the gate passes whole or fails | n/a: repeatable | n/a: no deadline of its own | ARBORA-HOST-R001.8 (the planner method needs the scope kg:read) | ARBORA-HOST-R001.8 (a new medulla client is read by the same gate) |
| `ARBORA-HOST-R008.1000` | n/a: the start takes no request input | ARBORA-HOST-R008.1004 (an unbound probe makes the process not ready) | n/a: one start in each process | ARBORA-HOST-R008.1000 (an error in a bind ends the start) | n/a: a new start binds again | n/a: no deadline of its own | ARBORA-HOST-R008.1004 (a request without authority is refused) | n/a: no state migrates |
| `ARBORA-HOST-R008.1003` | n/a: the start takes no request input | ARBORA-HOST-R008.1004 (an unbound probe makes the process not ready) | n/a: one start in each process | ARBORA-HOST-R008.1000 (an error in a bind ends the start) | n/a: a new start binds again | n/a: no deadline of its own | ARBORA-HOST-R008.1004 (a send without a session is refused) | n/a: no state migrates |
| `ARBORA-HOST-R008.1001` | ARBORA-HOST-R008.1001 (a call without a verified session gets a denied decision) | ARBORA-HOST-R008.1001 (a run whose agent has no entry in the library refuses the source as unavailable) | n/a: the decision is one frozen record | n/a: the decision is not stored | ARBORA-HOST-R008.1001 (an entry that exists is never written again) | n/a: one read of the session | ARBORA-HOST-R008.1001 (a session without a send scope is denied) | n/a: no stored shape changes |
| `ARBORA-HOST-R008.1002` | ARBORA-HOST-R008.1002 (a call without a verified session is denied) | n/a: an engine without a record writer leaves the message unrecorded, which is the stated behaviour of the mirror | n/a: the id of a record comes from its content | n/a: one record is one write | ARBORA-HOST-R008.1002 (the same message gives one node) | n/a: the ring of signals has a fixed size | ARBORA-HOST-R008.1002 (a session with only kg:read is denied) | n/a: no stored shape changes |
| `ARBORA-HOST-R047` | ARBORA-HOST-R047 (a start without a composed operation API stops) | ARBORA-HOST-R047 (the operation registry supplies the tools) | n/a: the host is built once | n/a: a start is whole or stops | n/a: a second start gives the same result | n/a: no deadline of its own | ARBORA-HOST-R047 (only the intent tools are listed) | ARBORA-HOST-R047 (a corrected setting or text and a new start) |
| `ARBORA-HOST-R047.1` | ARBORA-HOST-R047.1 (the start stops and names both settings) | ARBORA-HOST-R047.1 (the engine program or a running engine) | n/a: the host is built once | n/a: a start is whole or stops | n/a: a second start gives the same result | n/a: no deadline of its own | ARBORA-HOST-R047.1 (the engine's own credentials decide) | ARBORA-HOST-R047.1 (a corrected setting or text and a new start) |
| `ARBORA-HOST-R047.2` | ARBORA-HOST-R047.2 (a connector that reuses a credential is refused) | ARBORA-HOST-R047.2 (no secret store is needed) | n/a: the host is built once | n/a: a start is whole or stops | n/a: a second start gives the same result | n/a: no deadline of its own | ARBORA-HOST-R047.2 (no credential is reused) | ARBORA-HOST-R047.2 (a corrected setting or text and a new start) |
| `ARBORA-HOST-R047.3` | ARBORA-HOST-R047.3 (another tool name is unavailable) | ARBORA-HOST-R047.3 (the served intent tools) | n/a: the host is built once | n/a: a start is whole or stops | n/a: a second start gives the same result | n/a: no deadline of its own | ARBORA-HOST-R047.3 (the caller's authority goes with the call) | ARBORA-HOST-R047.3 (a corrected setting or text and a new start) |
| `ARBORA-HOST-R047.4` | ARBORA-HOST-R047.4 (an unknown name fails the build) | ARBORA-HOST-R047.4 (the registry is the reference) | n/a: the host is built once | n/a: a start is whole or stops | n/a: a second start gives the same result | n/a: no deadline of its own | n/a: a text grants nothing | ARBORA-HOST-R047.4 (a corrected setting or text and a new start) |
| `ARBORA-HOST-R047.5` | ARBORA-HOST-R047.5 (an unknown profile is refused) | ARBORA-HOST-R047.5 (n/a: the command needs no service) | n/a: the host is built once | n/a: a start is whole or stops | n/a: a second start gives the same result | n/a: no deadline of its own | ARBORA-HOST-R047.5 (a secret value is masked) | ARBORA-HOST-R047.5 (a corrected setting or text and a new start) |
| `ARBORA-HOST-R047.6` | n/a: the test sends valid calls | ARBORA-HOST-R047.6 (an engine that does not start ends the start with its reason) | n/a: one host at a time | n/a: a start is whole or stops | n/a: each write has its own key | ARBORA-HOST-R047.6 (the start has the deadline of the test) | n/a: one local person | n/a: an empty home has no older data |
| `ARBORA-HOST-R054` | ARBORA-HOST-R054 (a loop outside the list is refused) | ARBORA-HOST-R054 (without the metrics extra the gauges do nothing) | n/a: one writer for each loop | ARBORA-HOST-R054 (a failed tick has finished) | n/a: a gauge holds the last value only | ARBORA-HOST-R054 (a hanging tick keeps the old time) | n/a: `/metrics` keeps its own check | n/a: no stored format |
| `ARBORA-HOST-R055` | ARBORA-HOST-R055 (a name that the class does not have fails the test) | n/a: no new dependency | n/a: a static check | n/a: the check passes whole or fails | n/a: repeatable | n/a: no deadline of its own | n/a: no authority is exercised | n/a: no migration |

## Row test entries

- `ARBORA-HOST-R001.8`: `tests/mcp_server/test_engine_wiring_gate.py::test_every_served_engine_method_is_an_eg_coroutine` (every served method exists in the installed client) and `tests/mcp_server/backing/test_engine_tools_typed_views.py::test_a_typed_view_is_answered_with_its_fields` (a typed result keeps its fields). `tests/core/test_answer_json.py` holds each form, and `tests/architecture/test_json_of_answers.py::test_an_unknown_object_never_becomes_text` reads all code.
- `ARBORA-HOST-R045`: `tests/test_semantic_provisioning_wire.py::test_the_tenant_graph_is_created_with_a_graph_type_the_engine_serves` and `::test_an_existing_graph_of_another_type_stops_the_start` (L2); `tests/test_real_boot_tenant_graph.py::test_the_tenant_role_alone_opens_the_tenant_graph` and `::test_the_graph_of_another_tenant_stays_closed` and `::test_every_tenant_gets_the_graph_that_the_engine_keeps_for_it` (L4).
- `ARBORA-HOST-R048`: `tests/test_console_stop_signal.py::test_a_stop_during_the_start_runs_the_exit_hooks` (L2), `::test_a_stop_that_comes_while_an_object_is_cleaned_up_is_not_lost` (L2) and `tests/test_console_stop_signal.py::test_a_stop_during_the_start_of_a_real_host_leaves_no_engine` (L3).

## Owner rows filed for the 3.3.7 seams
Each entry names the test that proves the row Outcome.
- `ARBORA-HOST-R031.2`: `tests/a2a/test_run_capacity.py::test_a_run_reserves_spend_writes_the_lease_id_and_refuses_over_the_cap` (L3, planned) proves the Outcome.
  - Tests: `tests/a2a/test_run_capacity.py::test_a_run_reserves_spend_writes_the_lease_id_and_refuses_over_the_cap`
  - Fixture: `spend_cell_engine_double`, an engine recording `AcquireCapacity` with a cell of capacity 100000 and a run request of `token_ceiling` 60000 twice.
  - Asserts: the first run gets a lease and `spend_lease_id` in its metadata and receives `token_ceiling` 60000; replay with the same run id returns the same lease; a workstream with no cell runs with no reservation.
  - Negative: the second concurrent run of 60000 is refused with SPEND_CAP_EXCEEDED before any claim; a missing cell on settle surfaces SPEND_CELL_UNSET unchanged; no local counting happens; an engine double that refuses the priority surfaces PRIORITY_NOT_ALLOWED_FOR_RESOURCE and the run is not claimed.
- `ARBORA-HOST-R031.3`: `tests/a2a/test_run_capacity.py::test_a_second_writer_in_one_checkout_is_refused_naming_the_holder` (L3, planned) proves the Outcome.
  - Tests: `tests/a2a/test_run_capacity.py::test_a_second_writer_in_one_checkout_is_refused_naming_the_holder`
  - Fixture: `checkout_engine_double`, one checkout cell of capacity 1 and two write runs on the same host and path.
  - Asserts: the first run holds the lease; the second is refused with CAPACITY_CHECKOUT_HELD carrying the first work item id; after the first terminal commit the second is admitted; a read-only run takes no lease.
  - Negative: a release that the engine answers `stale_fence`, and one that it answers `expired`, are logged and never turn the committed run into an error.
- `ARBORA-HOST-R031.4`: `tests/a2a/test_run_capacity.py::test_every_terminal_commit_carries_the_measured_usage_or_leaves_it_out` (L3, planned) proves the Outcome.
  - Tests: `tests/a2a/test_run_capacity.py::test_every_terminal_commit_carries_the_measured_usage_or_leaves_it_out`
- `ARBORA-HOST-R054`: `tests/observability/test_loop_ticks.py::test_a_running_loop_moves_and_a_hanging_one_keeps_its_time` (planned) (L2) proves the Outcome.
- `ARBORA-HOST-R055`: `tests/architecture/test_service_calls_exist.py::test_each_call_on_a_port_of_the_services_has_a_target` (planned) (L2), and `test_the_reader_sees_a_call_without_a_target` in the same file.
- `ARBORA-HOST-R039.4.1`: Test: `tests/observability/test_observability_state.py::test_a_network_host_stores_the_window_as_its_own_service_write` (L2), `tests/observability/test_gateway_health_evidence_live_path.py::test_a_lost_window_is_counted_and_logged_once` (L1).
- `ARBORA-HOST-R008.1009`: Tests: `tests/observability/test_telemetry.py::test_the_configured_key_pair_signs_the_export_in`; `tests/observability/test_telemetry.py::test_an_explicit_header_wins_over_the_configured_pair`; `tests/observability/test_telemetry.py::test_a_refused_export_is_reported_once_and_counted`.
  - Fixture: `commit_engine_double`, an engine that records `CommitWorkItemResult`; one run for each end (succeeded, failed, stopped at the budget, cancelled) with a usage block of 100 input and 50 output tokens in 3 requests.
  - Asserts: each of the four commits carries `total_tokens` 150, `input_tokens` 100, `output_tokens` 50 and `requests` 3; a block with `usage_known` false and 2 requests sends only `requests` 2; a block with only `total_tokens` sends no input or output count.
  - Negative: a run with no block sends no `usage`; a count of -1 is left out; no unknown count is ever sent as 0.
- `ARBORA-HOST-R047`: rollup; closes with its children.
- `ARBORA-HOST-R047.1`: `tests/deployment/test_engine_endpoint.py::test_an_engine_that_arbora_starts_is_used_like_a_configured_one` (L2).
- `ARBORA-HOST-R047.2`: `tests/fleet/test_credential_reuse_composed.py::test_a_host_without_a_secret_store_starts_with_the_ports_unbound` (L2).
- `ARBORA-HOST-R047.3`: `tests/mcp_server/test_harness_host.py::test_the_record_binds_native_tools_fleet_and_keepalive` (L2). `tests/mcp_server/test_run_tool_contracts.py` looks at each parameter of each tool (L2).
- `ARBORA-HOST-R047.4`: `tests/skills/test_skill_tool_names.py::test_each_operation_that_a_skill_names_is_offered` (L2).
- `ARBORA-HOST-R047.5`: `tests/deployment/test_config_generator.py::test_the_command_line_writes_explains_and_checks_a_configuration` (L2).
- `ARBORA-HOST-R047.6`: `tests/deployment/test_fresh_installation_real_engine.py::test_a_fresh_installation_finds_writes_and_reads_over_http` and `tests/deployment/test_fresh_installation_real_engine.py::test_a_fresh_installation_finds_writes_and_reads_over_mcp` (L3); `tests/test_real_boot_everyday_person.py::test_a_person_with_the_basic_role_finds_writes_and_reads` (L3).
- `ARBORA-HOST-R049`: planned L2, a rendered deployment names one model for the agents and the planner, and the doctor names a value that differs.
