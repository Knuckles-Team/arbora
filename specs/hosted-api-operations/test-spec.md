# Hosted API and intent operations — test contract

## Acceptance tests

Governing [spec](spec.md).

| Test | Requirements | Setup and observation |
|---|---|---|
| HO-T01 | HO-01, HO-07 | From a pinned public engine wheel enumerate `is_wire_callable` methods. Compare with curated/generated op bindings and explicit live exclusions. Fail on omissions, stale exclusions, duplicate ownership, or an unregistered Arbora route/tool. Regenerate artifacts twice and compare bytes/digest. |
| HO-T02 | HO-02 | Table-drive human, service, delegated agent, tenants, exact scopes, and surfaces through `invoke`. Assert same allow/deny code on MCP, HTTP and A2A; extra fields and identity/tenant spoofing fail before a handler call. |
| HO-T03 | HO-02, HO-08 | A service op with domain scope but no caller subject read fails. Subject-read plus service grant succeeds and creates a caller-owned record. Revoke either permission before deferred dispatch and assert zero effect. Cross-tenant subject always fails. |
| HO-T04 | HO-03 | Exact idempotent write replays one receipt; a missing key fails. Fuzzy mutation returns preview and creates no effect. Destructive plan is single-use and rejects expired, changed params, actor, tenant, policy revision or registry digest. Console-only admin rejects MCP/A2A confirmation and accepts same-human fresh-MFA console confirmation. |
| HO-T05 | HO-03, ARBORA-OPS-R036 | Make durable audit reservation fail: handler must not run. After effect, simulate audit outcome-link failure: return `INDETERMINATE`, retain reservation, and reconcile once. Assert no false rollback and no raw parameter value in durable audit. |
| HO-T06 | HO-04 | Discover each fleet item kind. Load a native tool and prove `tools/list`, direct native call and `act fleet.call` reach identical `invoke` policy/audit. Revoke scope/PDP rule, assert next call denied, tool removed and notification sent/queued. Cap 64 and hard 256. Explicit LRU. Idle TTL. Fallback usable when client ignores list-change. |
| HO-T07 | HO-05 | Generated HTTP route and MCP verb for one read and one effect reach the same service mock. Bearer and cookie+CSRF variants. Cursor paging. Idempotency header. Protocol routes inventoried. Retired route absent only after generated consumer exists. |
| HO-T08 | HO-06 | Every published engine code maps without rewording; unknown engine code is a contract failure. Fleet code/target preserved. Error envelope is stable and privacy scrubbed. Registry digest appears on success/error, registry ETag, and MCP instructions. Stable-operation breaking diff fails compatibility check. |
| HO-T09 | HO-07 | Exercise one representative typed op from each listed domain through the generated client. Missing upstream dependency returns `UNAVAILABLE` and is absent from usable discovery. No domain handler directly opens an engine, agent or child transport outside its public port. |
| HO-T10 | HO-08 | Per identity mode and PDP state: policy-off retains scope filter. Policy-on outage fails closed. Admin scope never implies delegate. Policy revision invalidates loaded items. Destructive/admin decisions are uncached. Discovery sets match across MCP, HTTP and A2A for one principal. |
| HO-T11 | HO-09 | On clean public checkout, install pinned dependencies and run focused tests without private endpoints/sibling trees. In CI provision ephemeral local services, call served MCP and HTTP on the same request, and verify one durable result and audit pair. |
| HO-T12 | HO-10 | Generate the former-tool/route inventory; every name is mapped or has reviewed drop reason. Use the generated Python and TypeScript clients in a real caller test. Search published source for retired names and verify no active consumer uses an old route. |
| HO-T13 | HO-11 | Boot one FastMCP loop and multiplexer. Enumerate tools, routes, and methods; compare them with the registry and protocol list. Remove one resident registration in a fixture; assert startup fails. A loaded forwarder is the only runtime addition. Its body calls invoke.
| HO-T14 | ARBORA-OPS-R039 | Build the dashboard router. All 15 old method and path pairs present |
| HO-T15 | ARBORA-OPS-R039 | Read-only caller on mutating routes. 403; API-key caller passes; health open |
| HO-T21 | ARBORA-OPS-R041 | Discover registry widgets. genius_agent absent |
| HO-T22 | ARBORA-OPS-R021.4.1 | Run `tests/api/test_runs_ops.py::test_run_trace_reader_is_runtime_checkable_protocol`; it must pass and bind to this row. |
| HO-T23 | ARBORA-OPS-R021.4.2 | Run `tests/api/test_runs_ops.py::test_adapter_calls_engine_wire_method`; it must pass and bind to this row. |
| HO-T24 | ARBORA-OPS-R021.4.3 | Run `tests/api/test_runs_ops.py::test_run_metrics_models_reject_unknown_fields`; it must pass and bind to this row. |
| HO-T25 | ARBORA-OPS-R021.4.4 | Run `tests/api/test_runs_ops.py::test_runs_metrics_passes_engine_values_through`; it must pass and bind to this row. |
| HO-T26 | ARBORA-OPS-R021.4.5 | Run `tests/api/test_runs_ops.py::test_runs_get_returns_termination_context_and_applied_config`; it must pass and bind to this row. |
| HO-T27 | ARBORA-OPS-R021.4.6 | Run `tests/api/test_runs_ops.py::test_runs_ops_registered_with_existing_scopes`; it must pass and bind to this row. |
| HO-T28 | ARBORA-OPS-R061 | Planned test path: `tests/api/test_usage_indexed_served.py::test_indexed_usage_projection`. It remains unexecuted. See the R061 served-acceptance cases below. |
| HO-T29 | ARBORA-OPS-R063 | Planned test path: `tests/api/test_retrieval_evaluation_served.py::test_evaluation_and_original_utf8_context`. It remains unexecuted. See the R063 served-acceptance cases below. |
| HO-T30 | ARBORA-OPS-R003 | Planned test path: `tests/fleet/test_harvest_removed.py::test_multiplexer_has_no_skill_prompt_harvest_path`. Assert arbora.fleet.multiplexer defines none of the harvest functions and no module in the package imports them. It remains unexecuted. |
| HO-T31 | ARBORA-OPS-R025.1 | Planned test path: `tests/api/test_client_invoke.py::test_unknown_operation_makes_zero_calls_and_digest_mismatch_is_refused`. Assert an unknown op id raises before any transport call and a mismatched meta registry digest raises. It remains unexecuted. |
| HO-T34 | ARBORA-OPS-R024.1.1 | Planned test path: `tests/api/test_telemetry_export_ops.py::test_export_formats_backend_opt_in_and_refused_cases`. Served test of telemetry export formats, opt-in backend selection and refusals over HTTP and MCP. It remains unexecuted. |
| HO-T36 | ARBORA-OPS-R022.4 | Planned test path: `tests/api/test_loop_feedback_ops.py::test_loop_status_run_pause_fail_closed_until_bound`. Served test that the loop facade exposes status, run and pause, and refuses an unscoped or replayed call. It remains unexecuted. |

## Drift and scanner acceptance

Run `uv run pytest tests/api tests/fleet tests/mcp_server tests/gateway`, `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy arbora`, `uvx --from pre-commit==4.6.0 pre-commit run --all-files`, `uv build --wheel --out-dir dist`, and the repository's pinned scanner hooks. CCCC and KISS must stay within repository thresholds; jscpd adds zero clone pairs; Dupehound adds no new clones. Static checks reject transport calls outside the fleet executor, operation surfaces outside the registry, duplicate middleware authority, and frontend raw API bypass. Record exact command, tool versions, commit SHA, CI URL, and pass/fail in `evidence.md` before recording completed acceptance; `evidence.md` is created when evidence exists. Never invent a pass from this spec.

## Spec-audit rollup tests

- ARBORA-OPS-R050: the hot-path proof test passes and the typed refusal leaves no effect.
- ARBORA-OPS-R051: the hot-path proof test passes and the typed refusal leaves no effect.
- ARBORA-OPS-R052.4/.5/.6: `tests/integration/test_projection_scope.py` holds visible projections fixed while varying only hidden projections. Caller-visible response contents, counts, refusal details and trace fields must remain identical. A denied caller cannot read withheld counts through any audit view; its operator-audit request refuses without indirect count leakage. A separately authorized operator can read the withheld count. The typed refusal leaves no effect.
- ARBORA-OPS-R053: the hot-path proof test passes and the typed refusal leaves no effect.

R050/R051/R053 served fixtures cross shared invoke into public EG producer ports. They check engine verdict provenance and typed unavailability when a producer is absent. R051 uses MEDULLA-DECISION-ENGINE-R138 for scorer/verdict decisions and R133 for quotas/trace commits; AU only runs probes. R053 uses engine retrieval/context decisions and SDK source ingestion. Discovery fixtures use FLEET-R029 find/act/manage over R011/R013 registry machinery, with no retired fleet meta-tools or duplicate registry.

## Planned served acceptance for run reads

All paths below are planned tests, not execution receipts. Each test must bind its exact requirement ID.
The fixture must enter REST and MCP, traverse authorization and registration, and reach an engine-backed reader.

| Requirement | Planned test path | Positive served requirement | Negative served requirement |
|---|---|---|---|
| ARBORA-OPS-R021.4.1 | `tests/api/test_runs_metrics_node.py::test_reader_binding` | Both operations reach the bound reader with caller authority. | Missing binding returns `UNAVAILABLE` with no engine call. |
| ARBORA-OPS-R021.4.2 | `tests/api/test_runs_metrics_node.py::test_validated_trace_readback` | An ingested trace and decision edge survive engine readback. | Invalid ingestion stores nothing; another tenant cannot reveal the trace. |
| ARBORA-OPS-R021.4.3 | `tests/api/test_runs_served.py::test_metrics_grouping_and_abstention` (planned) | Mixed solved and failed traces preserve engine cost and grouping. | Zero solved traces abstain; malformed numeric values refuse. |
| ARBORA-OPS-R021.4.4 | `tests/api/test_runs_served.py::test_metrics_authority` (planned) | Authorized filters reach the engine unchanged. | Denied scope makes no engine call; no local aggregate replaces failure. |
| ARBORA-OPS-R021.4.5 | `tests/api/test_runs_served.py::test_summary_and_plan_projection` | Fields map exactly; an authorized fresh plan preserves order and revision. | Missing plan export stays unavailable; wrong-run, expired and regressing snapshots reveal no items. |
| ARBORA-OPS-R021.4.6 | `tests/api/test_runs_metrics_node.py::test_registered_rest_mcp_parity` | Generated clients invoke both registered transports with equal results. | Absent operation and malformed envelopes refuse without dispatch. |

## Planned versioned memory served acceptance

Each case must bind its exact child ID and enter real HTTP and MCP serving.
Use disposable durable engine storage and authenticated callers; do not mock transport, authorization, the host or persistence.
These paths are planned acceptance, not passing test receipts.

| Requirement | Planned test | Positive served requirement | Negative served requirement |
|---|---|---|---|
| ARBORA-OPS-R024.4.1 | `tests/api/test_memory_files_served.py::test_models_and_port_preserve_tagged_outcomes` | Generated outcomes survive the actual HTTP/MCP adapter and engine readback. | Missing methods refuse; a refused result has no shared head or stored receipt. |
| ARBORA-OPS-R024.4.2 | `tests/api/test_memory_files_served.py::test_read_list_preserve_scope_and_cursor` | Authorized listing retains stable ordering; exact revision reads return matching bytes. | Wrong-scope or expired cursors disclose no metadata; denied read reveals no existence. |
| ARBORA-OPS-R024.4.3 | `tests/api/test_memory_files_served.py::test_competing_saves_preserve_both_versions` | Two clients save one base; the stale save retains both versions across restart. | Capacity failure retains nothing; stale resolution leaves the accepted head unchanged. |
| ARBORA-OPS-R024.4.4 | `tests/api/test_memory_files_served.py::test_materialization_ack_checks_generation` | A fresh acknowledgment permits EG in_sync only after successful materialization. | Observe a new edit without changing the head, then deliver an older acknowledgment; it must refuse. |
| ARBORA-OPS-R024.4.5 | `tests/api/test_memory_files_served.py::test_authority_and_replay_are_non_disclosing` | Authorized same-body replay returns one durable receipt and performs no duplicate effects. | Denied existing, absent and creation requests match; changed-body replay and revoked replay disclose no head. |
| ARBORA-OPS-R024.4.6 | `tests/api/test_memory_files_served.py::test_complete_served_memory_file_journey` | Real host, Arbora and durable engine complete listing, conflict, resolution and acknowledgment. | Reject browser acknowledgment, symlink escape and unavailable producer; no mocked transport or persistence. |

## Owner-bound projection acceptance (ARBORA-OPS-R054–R058, R061, R063)

- `tests/api/test_agent_browser_ops.py::test_benchmark_activation_requires_technique_bound_evidence`: cover all five techniques, exact model/configuration, measured gain or non-regression, mismatched receipts, and no activation on refusal.
- `tests/api/test_ops_admin_ops.py::test_process_remediation_requires_run_bound_approval`: cover proposal-only behavior, explicit run/process-bound approval, stale or mismatched evidence, and zero process effects on refusal.
- `tests/api/test_decide_ops.py::test_changeset_review_binds_revision_classes_and_findings`: cover exact source revision, five flaw classes, evidence references, impact filtering, and refusal for missing or mismatched producer results.
- `tests/api/test_write_back_models.py::test_prompt_json_roundtrip_and_difference_oracle_is_stable`: cover stable serialization, semantic equivalence, true semantic changes, and source-effect refusals.
- `tests/gateway/test_schema_context_api.py::test_table_browser_projection_requires_owner_binding`: cover authorized data, denied scope, missing producer, and zero calls/effects on refusal. Add served WebUI consumer acceptance after owner contracts publish. These tests are proposed; none has run.
- ARBORA-OPS-R061: Planned paths: `tests/api/test_usage_indexed_ops.py::test_query_maps_filters_and_cursor_to_eg` and `tests/api/test_usage_indexed_served.py::test_indexed_usage_projection`. Serve authenticated HTTP and MCP, then enter ObservabilityView.tsx. Reconcile each model/project/agent group against an independent EG ledger. Check four disjoint counters and producer-derived totals. Check exact rational aggregation and half-even rounding once per final group/category. Verify PriceTableV1, minor units, accounting/currency revisions, coverage, index watermark, cursor, and pinned-FX separation. Check the R010.101 p95 limit: 500 ms from authenticated-handler entry through serialization. Use 1,000,000 indexed traces, 32 readers, and 1,000 fixed-window queries. Verify denied or foreign tenants, stale cursors/revisions, and absent, invalid, or exceeded profile evidence. Unknown attribution, price, and currency retain reasons and never become zero or a mixed-currency total. These cases are planned; none is a runtime receipt.
- ARBORA-OPS-R063: Planned operation test: `tests/api/test_retrieval_evaluation_ops.py::test_comparison_forwards_identical_inputs`. Planned served test: `tests/api/test_retrieval_evaluation_served.py::test_evaluation_and_original_utf8_context`. Serve two registered algorithms over one corpus, complete labeled query set, query-set ID/revision/digest, evaluator revision, and k. Use k from 1 through 1000. Keep corpus, labels, query set, evaluator, and query inputs identical across algorithms. Check each settings digest against that algorithm's pinned configuration. Check the hits_at_k denominator is the full identically labeled query set. Check the numerator counts queries with at least one relevant result in top k. Independently verify producer numerator, denominator, metric, and result digests through Arbora and WebUI reads. Exercise composed, decomposed, and multibyte text. Each half-open byte span must slice original stored bytes and match the stored-text digest. Escape HTML-hostile source before highlighting. Verify highlights preserve original byte spans. If normalization is used, check its separate NFC digest and validated map to original bytes. Refuse missing labels and zero denominators. Refuse mismatched corpus, labels, evaluator, or query inputs. Refuse missing or mismatched per-algorithm settings digests. Refuse incomplete results and denied or cross-tenant reads. Refuse stale cursors/revisions and invalid offsets/maps. Refuse 101 spans or any span over 8 KiB. These cases are planned, not runtime receipts.

## Additional owner requirements

- `ARBORA-OPS-R024.1.1`: Future tests cover acceptance and refusals in requirements.md. Tests have not run.
- `ARBORA-OPS-R022.3`: Future tests cover acceptance and refusals in requirements.md. Tests have not run.
- `ARBORA-OPS-R022.4`: Future tests cover acceptance and refusals in requirements.md. Tests have not run.
- `ARBORA-OPS-R053.7`: Future tests cover acceptance and refusals in requirements.md. Tests have not run.
- `ARBORA-OPS-R021.2.1.1`: Future tests cover acceptance and refusals in requirements.md. Tests have not run.
- `ARBORA-OPS-R050.2.1`: Future tests cover acceptance and refusals in requirements.md. Tests have not run.
- `ARBORA-OPS-R009.1`: Future tests cover acceptance and refusals in requirements.md. Tests have not run.
- `ARBORA-OPS-R053.8`: Future tests cover acceptance and refusals in requirements.md. Tests have not run.
- `ARBORA-OPS-R059`: Planned `tests/api/test_evolution_metrics_served.py::test_proposal_metrics_preserve_owner_join_and_denial` proves the owner binding and served acceptance in plan.md. Cover HTTP, MCP, and the named browser consumer. No execution is claimed.
- `ARBORA-OPS-R060`: Planned `tests/api/test_sessions_served.py::test_full_manifest_sessions_and_costs_survive_restart` proves the owner binding and served acceptance in plan.md. Cover HTTP, MCP, and the named browser consumer. No execution is claimed.
- `ARBORA-OPS-R062`: Planned `tests/api/test_graph_changes_served.py::test_two_clients_recover_and_reauthorize_committed_feed` proves the owner binding and served acceptance in plan.md. Cover HTTP, MCP, and the named browser consumer. No execution is claimed.
- `ARBORA-OPS-R064`: Planned `tests/api/test_viewport_served.py::test_billion_point_viewport_keeps_bins_selection_and_byte_bounds` proves the owner binding and served acceptance in plan.md. Cover HTTP, MCP, and the named browser consumer. No execution is claimed.
- `ARBORA-OPS-R065`: Planned `tests/api/test_meeting_served.py::test_corrected_final_transcript_binds_selected_summary_provider` proves the owner binding and served acceptance in plan.md. Cover HTTP, MCP, and the named browser consumer. No execution is claimed.
- `ARBORA-OPS-R066`: Planned `tests/api/test_bookmarks_served.py::test_search_relationships_and_exports_share_authorized_snapshot` proves the owner binding and served acceptance in plan.md. Cover HTTP, MCP, and the named browser consumer. No execution is claimed.

## ARBORA-OPS-R025.1: Generated Python invocation

Run the client emitted by scripts/gen_api.py against an injected transport.
Unknown operations must make zero calls. Missing or changed response digests
must refuse both success and error envelopes. Matching envelopes retain their
result, error details and metadata. These tests do not qualify a producer wheel.

R025.2 retains full deterministic generation, drift and installed-wheel proof.
The emitted-client fixture is not this acceptance.

| HO-QUERY-01 | ARBORA-OPS-R018.2.1 | `tests/api/test_query_ops.py`, `tests/api/test_registry_factory.py`, and `tests/api/test_resolve.py` prove provider method, scope and inner schema compatibility. They prove authorized fallback, verified caller graph binding and provider error propagation. Tests record the final transport; they do not qualify a live NL planner or compose the production schema validator. |

## ARBORA-OPS-R843 acceptance

| Case | Row | Proving test and observation |
|---|---|---|
| Evidence | `ARBORA-OPS-R843.1` | `tests/api/test_au_tool_parity.py::test_replaced_wrapper_methods_are_served`: each needed method is a generated operation. Every read tool maps only to a read-effect operation. |

## ARBORA-OPS-R067 acceptance

| Case | Row | Proving test and observation |
|---|---|---|
| Model | `ARBORA-OPS-R067.1` | `tests/api/test_research_ops.py::test_params_and_result_round_trip`: A round trip keeps every field. |
| Behavior | `ARBORA-OPS-R067.2` | `tests/api/test_research_ops.py::test_composes_four_steps_in_order`: The engine receives the query, the question and the work item in order. |
| Backend | `ARBORA-OPS-R067.3` | `tests/api/test_research_web_backends.py::test_explicit_archivebox_run`: A `backend=archivebox` run stores equal Documents. |
| Fallback | `ARBORA-OPS-R067.3` | `tests/api/test_research_web_backends.py::test_forced_fallback_run`: A failed primary page reaches `archivebox` once and records it. |
| Wiring | `ARBORA-OPS-R067.4` | `tests/api/test_research_web_served.py::test_served_invoke_reaches_handler`: A served call reaches the handler. |
| Refusal | `ARBORA-OPS-R067.5` | `tests/api/test_research_ops.py::test_research_web_refusals`: Each case returns its code and enqueues nothing. |
| Evidence | `ARBORA-OPS-R067.6` | `tests/api/test_research_ops.py::test_trace_names_decision_and_backends`: The trace holds the fields and no page text. |
| Hot-path proof | `ARBORA-OPS-R067.7` | `tests/api/test_research_web_served.py::test_research_web_default_archivebox_and_fallback`: Three served calls store equal Documents and cite the backend. |
| Admission | `ARBORA-OPS-R067.10` | Planned `tests/gateway/test_web_conformance_admission.py`: the served path accepts an exact current EG record. Missing, stale, revoked, mismatched and cross-tenant records cause zero backend calls. |
| Bound | `ARBORA-OPS-R067.9` | `tests/api/test_research_web_backends.py::test_hanging_archivebox_times_out_and_falls_back`: A backend that never answers fails with `timeout` and the other backend serves the page. |

Hot-path proof for `ARBORA-OPS-R067`: `tests/api/test_research_web_served.py::test_research_web_default_archivebox_and_fallback`.

## Connector sources (ARBORA-OPS-R020.6)

| Requirement | Case | Required assertion |
|---|---|---|
| `ARBORA-OPS-R020.6` | Connector sources served through the composed SDK sync runner | The rollup closes when `ARBORA-OPS-R020.6.1` through `ARBORA-OPS-R020.6.7` pass their proving tests. |
| `ARBORA-OPS-R020.6.1` | Model | `tests/ingest/test_connector_sources.py::test_source_record_shape` validates the record and refuses a malformed source ID. |
| `ARBORA-OPS-R020.6.2` | Behavior | `tests/ingest/test_connector_sources.py::test_list_sync_status_compose_runner` drives the three operations over a fake gateway and engine. |
| `ARBORA-OPS-R020.6.3` | Wiring | `tests/ingest/test_connector_sources.py::test_served_invocation_binds_ingest_runner` finds the composed runner in the operation runtime bindings. |
| `ARBORA-OPS-R020.6.4` | Refusal | `tests/ingest/test_connector_sources.py::test_refusals_fail_closed` covers each refusal and the failed WorkItem commit. |
| `ARBORA-OPS-R020.6.5` | Evidence | `tests/ingest/test_connector_sources.py::test_receipt_binds_work_item` compares the receipt job ID with the committed WorkItem. |
| `ARBORA-OPS-R020.6.6` | Hot-path proof | The test observes the declared source, a succeeded WorkItem and the ingested nodes with provenance. |
| `ARBORA-OPS-R020.6.7` | Pack inventory | The test lists one pack per declaring connector, reports `error` after a failed sync and refuses an unbound runner. |
| `ARBORA-OPS-R020.6.8` | Failure cause | `tests/ingest/test_connector_sources.py::test_a_failed_sync_carries_its_cause_to_the_receipt_and_job`, `::test_a_completed_sync_has_no_reason`; `tests/fleet/test_child_large_results.py::test_a_two_mib_child_result_reaches_arbora`. |

## Refusal causes and replay owners (ARBORA-OPS-R009.2, R009.3)

| Requirement | Case | Required assertion |
|---|---|---|
| `ARBORA-OPS-R009.2` | Refusal causes are logged | `tests/api/test_refusal_causes.py::test_refusal_cause_is_logged_with_request_id` observes the logged cause and the redacted envelope. |
| `ARBORA-OPS-R009.3` | Declared replay owners | `tests/api/test_refusal_causes.py::test_ops_modules_declare_replay_owners` finds `agents.run` and a test module's declaration. |
| `ARBORA-OPS-R009.4` | Typed refusal details | `tests/api/test_typed_refusal_details.py`; `tests/fleet/test_relay_session_recovery.py::test_a_prompt_called_without_its_arguments_is_a_typed_refusal`, `::test_declared_required_prompt_arguments_are_checked_before_the_child`. |

### ARBORA-OPS-R001 installed-wheel fixture acceptance

Copy all boot helpers into the isolated wheel test directory. Start the copied model helper, wait for readiness, and check a real HTTP completion. A missing helper must fail with its subprocess diagnostic before Arbora dispatch. Keep incompatible or absent published TUI dependencies visible as a qualification blocker, not a passing end-to-end result.

### ARBORA-OPS-R001 published TUI acceptance

Install the TUI from the locked test extra. Run `test_the_tui_headless_prompt_completes` with the installed console entry point. Require the expected model reply from the authenticated local stack. The installed-wheel job must report zero skips.


Test the actual serving-root binding and contextual read path. Cover concurrent callers, owner/session/tenant/graph mismatch, and stale credentials. Test missing kg:read, native auth refusal, absent generated methods, and null or malformed snapshots. Preserve future and expiry rejection. Source doubles establish mapping and admission only; no unpublished package substitutes for installed acceptance.

## ARBORA-OPS-R068 acceptance

| Case | Row | Proving test and observation |
|---|---|---|
| Component reads | `ARBORA-OPS-R068.1` | `tests/api/test_harness_ops_served.py::test_components_list_and_get_served`: A served round trip returns versions with their digests and valid intervals. |
| Lesson query | `ARBORA-OPS-R068.2` | `tests/api/test_harness_ops_served.py::test_lessons_retrieve_ranks_by_confidence`: The answer order follows the engine confidence ranking. |
| Evolution report | `ARBORA-OPS-R068.3` | `tests/api/test_harness_ops_served.py::test_evolution_report_denial_hides_both`: The denied caller sees the refusal and nothing else. |
| Adoption | `ARBORA-OPS-R068.4` | `tests/api/test_harness_ops_served.py::test_adopt_refuses_human_token`: A human-scoped caller cannot invoke the adoption. |

## ARBORA-OPS-R848 to R851 acceptance

| Case | Row | Proving test and observation |
|---|---|---|
| Source reads | `ARBORA-OPS-R848.1` | `tests/api/test_source_ops.py::test_source_reads_served`: tree, blob, history and blame return the engine content under the caller's path ACL. `tests/mcp_server/test_source_reader.py` proves the admitted engine reads, the per-method scope pre-checks and the projection limits. |
| Source writes | `ARBORA-OPS-R848.2` | `tests/api/test_source_writes.py::test_write_ops_are_destructive_plan_confirmed_and_identity_audited`: commit, land and revert admit per principal. A destructive call without an approved plan refuses. |
| Source diff reads | `ARBORA-OPS-R848.3` | `tests/api/test_source_ops.py::test_source_diff_served`: `source.diff` returns the engine diff between two refs under the caller's path ACL. |
| Landing policy | `ARBORA-OPS-R849` | `tests/api/test_source_writes.py::test_a_failing_gate_refuses_policy_denied_naming_the_gate`: a failing fast gate refuses before landing with zero effects. A post-landing failure records the engine bisect and revert decision. |
| Virtual checkout | `ARBORA-OPS-R850` | `tests/api/test_source_checkout.py::test_checkout_stream_resumable`: directories stream before blobs. A resumed fetch continues from the last acknowledged entry. |
| Git bridge | `ARBORA-OPS-R851` | `tests/api/test_git_bridge_served.py::test_clone_fetch_and_denied_path_over_smart_http`: clone and fetch stream the engine's pack over the smart-HTTP endpoint, a denied path answers HTTP 403, and `tests/api/test_git_bridge_served.py::test_push_is_not_served_and_an_unknown_want_makes_no_export` proves `git-receive-pack` answers `push_not_served`. Mirror sync is served by the repository-manager connector. |

## Graph-driven development, context, governance and row-engine operations

| Row | Proving test |
|---|---|
| `ARBORA-OPS-R848.4` | `tests/api/test_source_ops.py::test_edit_symbol_admitted_and_refusals_pass_through` |
| `ARBORA-OPS-R852` | See each child. |
| `ARBORA-OPS-R852.1` | `tests/api/test_harness_promotion_ops.py::test_registry_lists_three_operations` |
| `ARBORA-OPS-R852.2` | `tests/api/test_harness_promotion_ops.py::test_promote_rollback_round_trip` |
| `ARBORA-OPS-R853` | See each child. |
| `ARBORA-OPS-R853.1` | `tests/api/test_lifecycle_ops_served.py::test_registry_lists_lifecycle_operations` |
| `ARBORA-OPS-R853.2` | `tests/api/test_lifecycle_ops_served.py::test_defect_to_deployment_trace` |
| `ARBORA-OPS-R854` | See each child. |
| `ARBORA-OPS-R854.1` | `tests/api/test_retrieval_ops.py::test_feedback_and_scope_operations_listed` |
| `ARBORA-OPS-R854.2` | `tests/api/test_retrieval_ops.py::test_scope_and_feedback_served` |
| `ARBORA-OPS-R855` | See each child. |
| `ARBORA-OPS-R855.1` | `tests/api/test_resolve.py::test_catalog_class_ask_routes_to_the_engine_planner_ahead_of_ranking` |
| `ARBORA-OPS-R855.2` | `tests/api/test_governance_ops.py::test_term_review_and_search` |
| `ARBORA-OPS-R856` | See each child. |
| `ARBORA-OPS-R856.1` | `tests/api/test_quality_ops_served.py::test_registry_lists_quality_operations` |
| `ARBORA-OPS-R856.2` | `tests/api/test_quality_ops_served.py::test_quality_incident_served` |
| `ARBORA-OPS-R857` | See each child. |
| `ARBORA-OPS-R857.1` | `tests/api/test_sparql_protocol.py::test_routes_registered` |
| `ARBORA-OPS-R857.2` | `tests/api/test_sparql_protocol.py::test_protocol_query_and_update` |
| `ARBORA-OPS-R858` | See each child. |
| `ARBORA-OPS-R858.1` | `tests/api/test_wire_access_ops.py::test_registry_lists_wire_access_operations` |
| `ARBORA-OPS-R858.2` | `tests/api/test_wire_access_ops.py::test_grant_read_revoke` |

## Trust flags, curation review and query workspace operations

| Row | Proving test |
|---|---|
| `ARBORA-OPS-R855.3` | `tests/api/test_governance_ops.py::test_trust_flag_and_proposal_review` |
| `ARBORA-OPS-R855.4` | `tests/api/test_resolve.py::test_catalog_class_ask_routes_to_the_engine_planner_ahead_of_ranking` |
| `ARBORA-OPS-R855.5` | `tests/api/test_resolve.py::test_find_for_catalog_assets_points_at_the_graph_query_ops_first` |
| `ARBORA-OPS-R855.6` | `tests/api/test_resolve.py::test_catalog_question_is_not_routed_without_a_visible_nl_planner` |

## ARBORA-OPS-R860 acceptance

| Case | Row | Proving test and observation |
|---|---|---|
| Model | `ARBORA-OPS-R860.1` | A unit test round-trips each params model. |
| Behavior | `ARBORA-OPS-R860.2` | Tests assert the engine calls and no local verdict. |
| Wiring | `ARBORA-OPS-R860.3` | A served test reaches each handler through `invoke`. |
| Refusal | `ARBORA-OPS-R860.4` | A served test asserts each code and no engine commit. |
| Evidence | `ARBORA-OPS-R860.5` | A test reads the audit event. |
| Hot-path proof | `ARBORA-OPS-R860.6` | `tests/api/test_program_ops_served.py::test_optimize_promote_rollback_served` passes. |

Hot-path proof for `ARBORA-OPS-R860`: `tests/api/test_program_ops_served.py::test_optimize_promote_rollback_served`.
## Durable public run replay (ARBORA-OPS-R021.4.7)

`tests/api/test_run_replay.py` verifies the shared HTTP/MCP invocation path, owner-first reads, scope and permission refusals. It also checks child task identity, public-only payloads, exclusive cursors, duplicate IDs, terminal continuation and status mapping.
Native EG qualification must exercise the exact property-based `ORDER BY` and
parameter-bound `LIMIT` query against out-of-order durable RunEvent writes.

Cursor regression cases include an earlier terminal, gap and duplicate identity
before the requested anchor. The census bound is explicit, and served HTTP/MCP
checks preserve ACCESS_DENIED from owner lookup, metadata census and payload reads.

## ARBORA-OPS-R861 acceptance

| Check | Row | Proof |
|---|---|---|
| Model | `ARBORA-OPS-R861.1` | A unit test round-trips the document and rejects an unknown field. |
| Save | `ARBORA-OPS-R861.2` | A served test saves, updates, then replays a stale revision and sees the conflict. |
| Refusal | `ARBORA-OPS-R861.3` | Tests assert each refusal, no engine write, and zero query executions. |
| Read | `ARBORA-OPS-R861.4` | A served test lists owned and shared entries and gets one by id. |
| Preview | `ARBORA-OPS-R861.5` | A served test asserts the preview, `APPROVAL_REQUIRED` without a plan, and the effect after approval. |
| Share | `ARBORA-OPS-R861.6` | A served test grants, revokes and refuses a reader caller. |
| Evidence | `ARBORA-OPS-R861.7` | Tests assert cross-tenant isolation, non-disclosure and the audit event. |
| Wiring | `ARBORA-OPS-R861.8` | A served test reaches each handler through `invoke` over HTTP and MCP. |
| Hot-path proof | `ARBORA-OPS-R861.9` | `tests/api/test_dashboard_ops_served.py::test_save_share_list_conflict_delete_served` passes. |

Hot-path proof for `ARBORA-OPS-R861`: `tests/api/test_dashboard_ops_served.py::test_save_share_list_conflict_delete_served`.

## Shared execution explorer acceptance (pending)

- `ARBORA-OPS-R021.4.8`: preserve replay v1 fixtures and decoder refusals unchanged. Unsupported projection versions refuse explicitly. Use a root with two independent steps and a join, then a declared child/grandchild run. Assert stable keys despite repeated local names and distinct spawn/dependency edges. Compare cursor-aligned snapshot/replay; test duplicates, gaps, pagination, missing lineage, bounds and denied owners before hydration. The flat fixture does not prove recursive production.
- `ARBORA-OPS-R021.4.9`: read a permitted public summary, redacted tool event and separately authorized transcript. Assert missing transcript is unavailable, never empty success. Forge each owner/node/context binding; no payload leaks. Verify all interaction flags remain false for trace-only nodes and equivalent MCP/HTTP refusals.

### Flat execution snapshot source qualification

`tests/api/test_execution_graph.py` targets R021.4.8.1. It exercises the registered
read through HTTP and MCP. It checks canonical owner/run admission before protected reads
and plan binding rechecks. It also covers schema negotiation, edge direction,
run-qualified identities, private-field omission and bounded event evidence.
It preserves the existing replay v1 cases in `tests/api/test_run_replay.py`.
These tests use injected native responses and do not qualify a native service,
spawned children, transcript access, interaction or the full parent requirement.

### Scaffold publication (ARBORA-OPS-R021.4.5.1.2)

The operator-owned task-plan configuration carries no scaffold option; an object that names
`plan_scaffold` fails closed at startup (`test_malformed_settings_fail_closed`).
Real native acceptance must observe the initial scaffold and tool-driven revisions.
It must retain the executable TaskPlan and exact owner/fence/expiry binding.

R021.4.8.2 retains the installed root-child-grandchild and snapshot/update
reconciliation matrix above. No test in the flat slice claims this acceptance.

The R021.4.8.1 transition matrix covers all six step states against five task events.
It checks each allowed transition and exact refusal through the public projection.
Unknown and cyclic predecessor tests retain their fail-closed expectations.

### Installed native read boundary (2026-10-25 qualification extension)

Extend the existing Linux installed-wheel real-boot case, not a second host.
After a native WorkItem claim and checklist publication, call the actual HTTP
and MCP `runs.current_plan`, `runs.get`, `runs.events` and
`runs.execution_graph` registrations. Use controlled durable public-event
fixtures, explicitly not installed AU producer evidence. Compare transport
projections, reconnect with a fresh MCP client, and resume the exclusive event
cursor. A separately signed foreign-tenant credential must expose neither the
checklist nor replay. Only explicit unavailable results, known authority refusal
codes, or HTTP/MCP authentication 401/403 qualify. Backend errors and transport
failures never count as tenant-isolation evidence. Source tests exercise these
guards, not the native service. The fixture admits only one actor, so this case
does not claim same-tenant different-owner isolation.
No graph override may hide default serving-root routing.

Without an admitted executable TaskPlan, the flat graph must remain unavailable.
This case does not qualify positive flat topology or native task-plan production.
It excludes process restart, nested lineage, UI stale-state clearing and central continuation.
ARBORA-OPS-R021.4.8.2 remains open. Runtime evidence requires a hosted run of the installed candidate
with the exact locked published dependencies.

### Native current-plan owner routing (ARBORA-OPS-R021.4.5.1.1)

The served reader verifies the caller before resolving native admission.
It calls owner-bound GetRunWorkItem on the host's WorkItem graph with unchanged caller claims.
It validates the immutable run, tenant, subject and graph before reading plan payloads.
Missing or malformed admission yields unavailable. A foreign owner or tenant cannot expose a snapshot.
Native authorization refusals retain their codes. Neither request fields nor mutable metadata may select another graph.
Tests reject forged graph fields, identity drift and added scopes.
The failing real-boot assertion remains unchanged until the hosted serving path passes.

## Medulla companion rows (2026-10-28)

- `ARBORA-OPS-R069`: Future tests cover the acceptance and refusals in requirements.md. Tests have not run.
- `ARBORA-OPS-R070`: Future tests cover the acceptance and refusals in requirements.md. Tests have not run.
- `ARBORA-OPS-R071`: Future tests cover the acceptance and refusals in requirements.md. Tests have not run.
- `ARBORA-OPS-R072`: Future tests cover the acceptance and refusals in requirements.md. Tests have not run.
- `ARBORA-OPS-R073`: Future tests cover the acceptance and refusals in requirements.md. Tests have not run.

## Participant memory, operator hooks and assistant profiles

- `ARBORA-OPS-R009.6`: Test: `tests/api/test_operator_hooks.py::test_bootstrap_refuses_absent_write_or_recursive_hook` (module test). Test: `tests/api/test_operator_hooks.py::test_hooks_load_in_declared_order` (module test). Hot-path proof: `ARBORA-OPS-R009.9`.
- `ARBORA-OPS-R009.7`: Test: `tests/api/test_operator_hooks.py::test_input_hook_allow_redact_and_reject` (served: HTTP and MCP through the registry `invoke`) asserts the three decisions and the order of two hooks.
- `ARBORA-OPS-R009.8`: Test: `tests/api/test_operator_hooks.py::test_output_hook_redacts_and_rejects_and_replay_matches` (served: HTTP and MCP) asserts the replayed response equals the hooked response.
- `ARBORA-OPS-R009.9`: Test: `tests/api/test_operator_hooks.py::test_timeout_error_and_unknown_decision_reject_with_hook_failed` (served) and `::test_decisions_are_recorded_without_matched_text` (served). Hot-path proof: `tests/api/test_operator_hooks.py::test_two_hooks_through_http_and_mcp` enters through the HTTP route and the MCP tool.
- `ARBORA-OPS-R009.10`: Test: `tests/architecture/test_replay_owner_coverage.py::test_every_write_operation_declares_a_replay_owner` and `::test_the_check_flags_an_operation_that_loses_its_owner`.
- `ARBORA-OPS-R009.11`: Test: `tests/test_served_operation_api.py::test_a_served_task_list_denied_by_the_engine_answers_access_denied_not_internal`.
- `ARBORA-OPS-R024.7`: Test: `tests/api/test_preferences_served.py::test_preferences_round_trip_isolate_principals_and_conflict` (served: HTTP, recording engine).
- `ARBORA-OPS-R024.6`: Test: `tests/api/test_participant_ops_served.py::test_derivation_status_reaches_the_engine` (served: HTTP and MCP, loopback engine).
- `ARBORA-OPS-R897`: Satisfied only when every child is satisfied. Root journey: `tests/api/test_participant_ops_served.py::test_participant_memory_journey` (served: HTTP and MCP).
- `ARBORA-OPS-R897.1`: Test: `tests/api/test_participant_ops_served.py::test_models_build_the_engine_shapes` (module test).
- `ARBORA-OPS-R897.2`: Test: `tests/api/test_participant_ops_served.py::test_participant_put_and_member_add_round_trip` (served: HTTP and MCP) asserts replay by idempotency key and both refusal codes.
- `ARBORA-OPS-R897.3`: Test: `tests/api/test_participant_ops_served.py::test_scope_and_observation_round_trip_with_refusals` (served).
- `ARBORA-OPS-R897.4`: Test: `tests/api/test_participant_ops_served.py::test_turn_append_commits_and_enqueues` (served, loopback engine) and `::test_backlog_refusal_keeps_the_turn`.
- `ARBORA-OPS-R897.5`: Test: `tests/api/test_participant_ops_served.py::test_ask_and_card_return_citations_or_typed_refusals` (served).
- `ARBORA-OPS-R897.6`: Test: `tests/api/test_assistant_ops_served.py::test_profile_and_document_set_round_trip_and_run_reference` (served).
- `ARBORA-OPS-R897.7`: Test: `tests/api/test_participant_registration.py::test_registry_lists_every_operation_and_scope_is_registered` (module test). Test: `tests/api/test_participant_registration.py::test_engine_codes_map_to_status` (module test).
- `ARBORA-OPS-R897.8`: Test: `tests/api/test_participant_ops_served.py::test_participant_memory_journey` (served: HTTP and MCP).


## Row proofs

Each entry below names a row whose proof is the verification text of that row in [requirements.md](requirements.md).

| Row | Proof |
|---|---|
| `ARBORA-OPS-R005` | A contract test fails closed when the packaged engine error contract is absent or mismatched against the generated bindings. |
| `ARBORA-OPS-R017.2` | Test: `tests/api/test_finance_served.py::test_paper_action_requires_account_ownership` (L3) runs HTTP and MCP through `invoke`, with a loopback medulla engine. It asserts the owner succeeds once. It asserts another tenant gets `SUBJECT_ACCESS_DENIED` and a controlled provider records zero calls. |
| `ARBORA-OPS-R018.1` | Test: `tests/api/test_query_served.py::test_schema_list_and_get_reach_engine_under_owl_read` (L3). Test: `tests/api/test_query_served.py::test_schema_reads_refuse_without_owl_read_before_the_engine` (L3). |
| `ARBORA-OPS-R018.2.2` | Test: `tests/api/test_query_served.py::test_over_ceiling_budget_reaches_engine_unchanged` (L3) asserts the engine received the caller budget and the response shows the applied one. Test: `tests/api/test_query_served.py::test_unavailable_planner_refuses_without_fallback` (L3). Test: `tests/api/test_query_served.py::test_exhausted_budget_refusal_keeps_the_engine_code` (L3). |
| `ARBORA-OPS-R019.1` | Test: `tests/api/test_federation_ops.py::test_adapter_calls_engine_and_redacts` (L1). Test: `tests/api/test_federation_served.py::test_register_list_get_probe_redact_credentials` (L3) runs HTTP and MCP through `invoke`, with a loopback medulla engine. |
| `ARBORA-OPS-R019.2` | Test: `tests/api/test_federation_served.py::test_only_owner_shares_and_revocation_blocks_probe` (L3) runs HTTP and MCP through `invoke`, with a loopback medulla engine. It asserts the stranger never sees the source. |
| `ARBORA-OPS-R020.4` | Test: `tests/api/test_ingest_drift_embedding_ops.py::test_drift_ops_call_runner_with_tenant` (L1). Test: `tests/api/test_ingest_served.py::test_drift_repair_previews_then_applies_with_approval` (L3) runs HTTP and MCP through `invoke`, with a loopback medulla engine. |
| `ARBORA-OPS-R020.5` | Test: `tests/api/test_ingest_drift_embedding_ops.py::test_embedding_ops_call_runner_and_return_job_state` (L1). Test: `tests/api/test_ingest_served.py::test_reembed_creates_one_durable_job_per_key` (L3) runs HTTP and MCP through `invoke`, with a loopback medulla engine. |
| `ARBORA-OPS-R021.1` | Test: `tests/api/test_decide_ops.py::test_commit_calls_engine_client_not_runner` (L1). Test: `tests/api/test_decide_served.py::test_human_cannot_commit_and_result_has_provenance` (L3) runs HTTP and MCP through `invoke`, with a loopback medulla engine. |
| `ARBORA-OPS-R022.1` | A test confirms a work-item write requires the declared scope and that offers are visible only to their bound principal. |
| `ARBORA-OPS-R022.2.1` | Test: `tests/api/test_evolution_ops.py::test_status_reaches_runner_with_tenant_and_declares_loops_read` (L1). It is verified by the root slice test `tests/api/test_evolution_served.py::test_scopes_idempotent_run_and_pause`. (planned: the named files do not exist yet) |
| `ARBORA-OPS-R022.2.2` | Test: `tests/api/test_evolution_ops.py::test_schedules_list_reaches_runner_with_tenant_and_fails_closed` (L1). It is verified by the root slice test `tests/api/test_evolution_served.py::test_scopes_idempotent_run_and_pause`. (planned: the named files do not exist yet) |
| `ARBORA-OPS-R022.2.3` | Test: `tests/api/test_evolution_ops.py::test_proposals_list_reaches_runner_with_tenant_and_fails_closed` (L1). It is verified by the root slice test `tests/api/test_evolution_served.py::test_scopes_idempotent_run_and_pause`. |
| `ARBORA-OPS-R022.2.4` | Test: `tests/api/test_evolution_ops.py::test_run_requires_loops_control_and_key` (L1). Test: `tests/api/test_evolution_served.py::test_scopes_idempotent_run_and_pause` (L3) asserts one job for two calls with one key. |
| `ARBORA-OPS-R022.2.5` | Test: `tests/api/test_evolution_ops.py::test_pause_requires_loops_control_and_is_idempotent` (L1). It is verified by the root slice test `tests/api/test_evolution_served.py::test_scopes_idempotent_run_and_pause`. |
| `ARBORA-OPS-R024.3.1` | Test: `tests/api/test_usage_served.py::test_session_usage_forwards_caller_and_keeps_partial_coverage` (L3). It asserts forwarding, scope refusal, foreign-context refusal and preserved partial coverage. |
| `ARBORA-OPS-R024.3.2` | Test: `tests/api/test_usage_served.py::test_timing_is_validated_and_correlated_to_turn_receipts` (L3). It asserts the range bound, the typed refusal and absence of derived rate fields. |
| `ARBORA-OPS-R024.3.3` | Test: `tests/api/test_usage_served.py::test_grouped_usage_forwards_group_by_and_refuses_a_missing_shape` (L3). It asserts forwarding, the group fields, the null cost and currency pair, the malformed-group refusal and the `UNAVAILABLE` refusal against an engine contract without groups. |
| `ARBORA-OPS-R024.5` | Test: `tests/api/test_ops_admin_ops.py::test_backup_restore_require_step_up_and_audit` (L3). It asserts the plain-confirmation refusal, the step-up success and the audit fields. |
| `ARBORA-OPS-R032.2.2` | Test: `tests/mcp_server/test_browser_composition.py::test_mcp_server_refuses_eg_browser_without_factory` (L3). It asserts the startup refusal and that a factory-bearing start succeeds. |
| `ARBORA-OPS-R032.2.3.2.2` | Test: `tests/mcp_server/test_browser_composition.py::test_start_call_receives_the_root_boundary` (L3). It asserts the object passed to the supervisor is the root's boundary. |
| `ARBORA-OPS-R032.2.4` | Test: `tests/mcp_server/test_browser_composition.py::test_one_runtime_reaches_mcp_server_and_webui` (L3). |
| `ARBORA-OPS-R035.2` | Test: `tests/api/test_resident_tool_surface.py::test_running_server_lists_exactly_the_resident_tools` (L3). It boots the server and lists tools over MCP, then asserts the middleware denies nothing. |
| `ARBORA-OPS-R039.1` | Test: `tests/gateway/test_dashboard_route_census.py::test_dashboard_router_exposes_every_route` (L2). It fails when a pair is removed or added without editing the pinned set. |
| `ARBORA-OPS-R039.2` | Test: `tests/gateway/test_dashboard_api.py::test_write_routes_refuse_read_only_callers` (L3). It asserts 403 on four routes for a read caller and success for an API-key caller. |
| `ARBORA-OPS-R039.4` | Test: `tests/gateway/test_dashboard_api.py::test_malformed_source_is_422_and_unknown_service_is_404` (L3). It asserts both codes and zero engine calls on the 422. |
| `ARBORA-OPS-R039.5` | Test: `tests/gateway/test_dashboard_api.py::test_daemon_status_key_sets_are_pinned` (L2). It fails when any of the five keys is dropped. |
| `ARBORA-OPS-R039.6` | Test: `tests/gateway/test_dashboard_api.py::test_daemon_shards_reads_engine_snapshot_and_refuses_when_absent` (L3). It asserts the snapshot body, both refusals and no import of `knowledge_graph` modules. |
| `ARBORA-OPS-R039.7` | Test: `tests/gateway/test_dashboard_api.py::test_hydration_routes_call_served_ingest_and_keep_refusal_codes` (L3). It asserts the job identifier, the three refusal codes and the status shape. |
| `ARBORA-OPS-R039.9` | tests/gateway/test_dashboard_api.py: 403 cases unchanged; an import census shows no Meristem-internal import. |
| `ARBORA-OPS-R042.1` | Test: `tests/api/test_content_screening.py::test_closed_value_sets_and_opspec_origin` (L1). Verified by the root slice test. |
| `ARBORA-OPS-R042.2` | Test: `tests/api/test_content_screening.py::test_each_attack_class_and_masked_secret` (L1). It plants one case per class and one secret per pattern. |
| `ARBORA-OPS-R042.3` | Test: `tests/api/test_content_screening.py::test_invoke_calls_screen_then_redactor_in_order` (L3). It records call order through the served route. |
| `ARBORA-OPS-R042.4` | Test: `tests/api/test_content_screening.py::test_quarantine_and_unscreened_memory_write_refuse_with_zero_effects` (L3). It asserts both codes and no memory write. |
| `ARBORA-OPS-R042.5` | Test: `tests/api/test_content_screening.py::test_audit_holds_fields_and_no_secret_text` (L3). It asserts the four fields and the absence of the planted secret. |
| `ARBORA-OPS-R042.6` | Test: `tests/gateway/test_content_screening_hot_path.py::test_served_route_quarantines_hidden_instructions_and_masks_secrets` (L3). |
| `ARBORA-OPS-R050.1` | Test: `tests/api/test_policy_lifecycle.py::test_models_validate_fields_and_closed_change_set` (L1). Verified by the root slice test `tests/api/test_policy_lifecycle.py::test_policy_create_then_violating_plan_is_refused`. |
| `ARBORA-OPS-R050.3` | Test: `tests/api/test_policy_lifecycle.py::test_served_policy_request_reaches_engine_port_and_absent_producer_refuses` (L3). It asserts the engine call and zero effects without a producer. Admission: `tests/control_plane/test_policy_runs.py::test_port_refuses_when_the_engine_denies` and `::test_port_fails_closed_when_the_engine_is_unreachable` assert the port refusals, and `tests/api/test_plan_run_ops.py::test_native_plan_admission_refuses_through_the_policy_port` asserts the served plan admission refuses with `POLICY_DENIED` and `POLICY_UNAVAILABLE`; `::test_arbora_keeps_no_local_policy_authority` asserts the local authority is gone. |
| `ARBORA-OPS-R050.4` | Test: `tests/api/test_policy_lifecycle.py::test_three_refusals_have_zero_effects` (L3). It asserts each code and no plan run or policy write. |
| `ARBORA-OPS-R050.5` | Test: `tests/api/test_policy_lifecycle.py::test_audit_record_fields_for_change_and_refused_plan` (L3). |
| `ARBORA-OPS-R050.6` | Test: `tests/api/test_policy_lifecycle.py::test_policy_create_then_violating_plan_is_refused` (L3). |
| `ARBORA-OPS-R051.1` | Test: `tests/api/test_security_eval_models.py::test_models_validate_and_close_verdict_set` (L1). Verified by the root slice test. |
| `ARBORA-OPS-R051.2` | Test: `tests/api/test_security_eval_select.py::test_only_declared_catalog_entries_are_selected_and_cap_applies` (L2). It asserts selection comes from the engine answer and the cap holds. |
| `ARBORA-OPS-R051.3` | Test: `tests/api/test_security_eval_wiring.py::test_registry_lists_operation_and_binder_composes_ports` (L3). |
| `ARBORA-OPS-R051.4` | Test: `tests/api/test_security_eval_refusal.py::test_refusals_start_zero_probes` (L3). It asserts zero runner calls for each refusal. |
| `ARBORA-OPS-R051.5` | Test: `tests/api/test_security_eval_evidence.py::test_audit_record_fields` (L3). |
| `ARBORA-OPS-R051.6` | Test: `tests/api/test_security_evaluate_served.py::test_in_scope_target_yields_findings_and_out_of_scope_refuses` (L3). |
| `ARBORA-OPS-R052.1` | Test: `tests/api/test_projection_models.py::test_fields_are_validated_and_frozen` (L1). Verified by the root slice test. |
| `ARBORA-OPS-R052.2` | Test: `tests/api/test_projection_scope.py::test_exact_cover_and_partial_cover` (L2). |
| `ARBORA-OPS-R052.3` | Test: `tests/api/test_projection_wiring.py::test_registry_lists_operation_and_binder_composes_reader` (L3). |
| `ARBORA-OPS-R052.5` | Test: `tests/api/test_projection_evidence.py::test_operator_reads_withheld_count_and_denied_caller_cannot` (L3). |
| `ARBORA-OPS-R052.6` | Test: `tests/api/test_projection_scope_served.py::test_two_scopes_see_different_projection_sets` (L3). |
| `ARBORA-OPS-R053.1` | Test: `tests/api/test_interaction_space_models.py::test_models_validate_fields` (L1). Verified by the root slice test. |
| `ARBORA-OPS-R053.2` | Test: `tests/api/test_interaction_space_build.py::test_union_caps_and_directory_names` (L2). |
| `ARBORA-OPS-R053.3` | Test: `tests/api/test_interaction_space_wiring.py::test_served_request_reaches_composed_retriever_and_missing_producer_refuses` (L3). |
| `ARBORA-OPS-R053.4` | Test: `tests/api/test_interaction_space_refusal.py::test_three_refusals_run_zero_queries` (L3). |
| `ARBORA-OPS-R053.5` | Test: `tests/api/test_interaction_space_evidence.py::test_audit_record_fields` (L3). |
| `ARBORA-OPS-R053.6` | Test: `tests/api/test_retrieval_space_served.py::test_two_queries_yield_boundary_and_two_directories` (L3). |
| `ARBORA-OPS-R009.5` | Test: `tests/api/test_connector_approval_forward.py::test_destructive_call_carries_approval_ref` (L3) through the registry `invoke` over HTTP and MCP. |
| `ARBORA-OPS-R843.2` | Each module's disposition names an existing row or the harness; closes when the meristem importers are re-pointed. |
| `ARBORA-OPS-R054.1` | Test: `tests/api/test_serving_technique_served.py::test_missing_mismatched_or_regressing_evidence_refuses` (L3). It asserts each code and no commit. |
| `ARBORA-OPS-R054.2` | Test: `tests/api/test_serving_technique_served.py::test_activation_requires_technique_bound_evidence` (L3). It activates all five techniques and refuses one regressed receipt. |
| `ARBORA-OPS-R055.1` | Test: `tests/api/test_ops_admin_ops.py::test_process_proposal_is_proposal_only` (L3). It asserts the verdicts and zero process effects. |
| `ARBORA-OPS-R055.2` | Test: `tests/api/test_ops_admin_ops.py::test_process_remediation_requires_run_bound_approval` (L3). It asserts one application after approval and zero effects on mismatch. |
| `ARBORA-OPS-R059.1` | Test: `tests/api/test_evolution_metrics_served.py::test_models_round_trip_rust_vectors` (L1). |
| `ARBORA-OPS-R059.2` | Test: `tests/api/test_evolution_metrics_served.py::test_projection_forwards_caller_scope_and_keeps_partial_state` (L3). |
| `ARBORA-OPS-R059.3` | Test: `tests/api/test_evolution_metrics_served.py::test_denied_or_incomplete_requests_read_nothing` (L3). It asserts zero engine calls on the first two refusals. |
| `ARBORA-OPS-R059.4` | Test: `tests/api/test_evolution_metrics_served.py::test_dashboard_joins_proposal_to_trace_metrics` (L3). |
| `ARBORA-OPS-R060.1` | Test: `tests/api/test_sessions_served.py::test_models_are_closed_and_bound_page_size` (L1). |
| `ARBORA-OPS-R060.2` | Test: `tests/api/test_sessions_served.py::test_manifest_and_discovery_status_name_every_declared_harness` (L3). |
| `ARBORA-OPS-R060.3` | Test: `tests/api/test_sessions_served.py::test_denied_sources_are_partial_without_metadata` (L3). |
| `ARBORA-OPS-R060.4` | Test: `tests/api/test_sessions_served.py::test_refusals_expose_no_cross_tenant_sessions` (L3). |
| `ARBORA-OPS-R060.5` | Test: `tests/api/test_sessions_served.py::test_browser_discovers_browses_and_searches_every_harness` (L3). |
| `ARBORA-OPS-R061.1` | Test: `tests/api/test_usage_index_served.py::test_models_round_trip_rust_vectors_and_unknown_stays_unknown` (planned) (L1). |
| `ARBORA-OPS-R061.2` | Test: `tests/api/test_usage_index_served.py::test_projection_is_engine_aggregate_without_local_arithmetic` (planned) (L3). |
| `ARBORA-OPS-R061.3` | Test: `tests/api/test_usage_index_served.py::test_registry_lists_operation_and_binder_composes_reader` (planned) (L3). |
| `ARBORA-OPS-R061.4` | Test: `tests/api/test_usage_index_served.py::test_denied_stale_and_unproven_latency_expose_no_rows` (planned) (L3). |
| `ARBORA-OPS-R061.5` | Test: `tests/api/test_usage_index_served.py::test_browser_query_reconciles_with_independent_ledger` (planned) (L3). It checks the four counters, rounding, minor units, watermark, cursor and unknown reasons. |
| `ARBORA-OPS-R062.1` | Test: `tests/api/test_graph_changes_served.py::test_models_round_trip_rust_vectors` (L1). |
| `ARBORA-OPS-R062.2` | Test: `tests/api/test_graph_changes_served.py::test_stream_orders_events_and_reauthorizes_on_reconnect` (L3). |
| `ARBORA-OPS-R062.3` | Test: `tests/api/test_graph_changes_served.py::test_expired_cursor_returns_typed_recovery` (L3). |
| `ARBORA-OPS-R062.4` | Test: `tests/api/test_graph_changes_served.py::test_revocation_stops_delivery_and_limit_is_measured` (L3). |
| `ARBORA-OPS-R062.5` | Test: `tests/api/test_graph_changes_served.py::test_two_browsers_converge_under_gaps_reconnect_and_revocation` (L3). |
| `ARBORA-OPS-R063.1` | Test: `tests/api/test_retrieval_evaluation_served.py::test_models_round_trip_rust_vectors` (L1). |
| `ARBORA-OPS-R063.2` | Test: `tests/api/test_retrieval_evaluation_served.py::test_two_algorithms_match_independent_hits_at_k_ledger` (L3). |
| `ARBORA-OPS-R063.3` | Test: `tests/api/test_retrieval_evaluation_served.py::test_context_spans_slice_original_bytes_with_unicode` (L3). It uses composed and decomposed Unicode and multibyte text. |
| `ARBORA-OPS-R063.4` | Test: `tests/api/test_retrieval_evaluation_served.py::test_every_refusal_returns_before_any_result` (L3). |
| `ARBORA-OPS-R063.5` | Test: `tests/api/test_retrieval_evaluation_served.py::test_two_algorithms_match_independent_hits_at_k_ledger` (L3). |
| `ARBORA-OPS-R064.1` | Test: `tests/api/test_viewport_served.py::test_models_round_trip_rust_vectors` (L1). |
| `ARBORA-OPS-R064.2` | Test: `tests/api/test_viewport_served.py::test_limits_are_enforced_before_dispatch` (L3). |
| `ARBORA-OPS-R064.3` | Test: `tests/api/test_viewport_served.py::test_stale_tokens_and_bad_limits_return_no_usable_result` (L3). |
| `ARBORA-OPS-R064.4` | Test: `tests/api/test_viewport_served.py::test_scatter_and_line_interaction_over_large_source` (L3). |
| `ARBORA-OPS-R065.1` | Test: `tests/api/test_meetings_served.py::test_models_round_trip_vectors` (L1). |
| `ARBORA-OPS-R065.2` | Test: `tests/api/test_meetings_served.py::test_corrections_gaps_and_finalization_are_ordered` (L3). |
| `ARBORA-OPS-R065.3` | Test: `tests/api/test_meetings_served.py::test_each_local_and_hosted_route_records_provenance` (L3). Test: `tests/api/test_meeting_fleet_served.py::test_summarizer_port_dispatches_through_fleet_call` (L3). |
| `ARBORA-OPS-R065.4` | Test: `tests/api/test_meetings_served.py::test_denied_egress_and_stale_revision_make_zero_provider_calls` (L3). |
| `ARBORA-OPS-R065.5` | Test: `tests/api/test_meetings_served.py::test_ordered_corrections_finalization_and_provider_routes` (L3). |
| `ARBORA-OPS-R066.1` | Test: `tests/api/test_bookmarks_served.py::test_models_round_trip_and_schema_digests_are_stable` (L1). |
| `ARBORA-OPS-R066.2` | Test: `tests/api/test_bookmarks_served.py::test_search_and_relationships_share_one_snapshot_scope` (L3). |
| `ARBORA-OPS-R066.3` | Test: `tests/api/test_bookmarks_served.py::test_csv_escapes_formula_cells_and_json_preserves_unknown_metadata` (L2). |
| `ARBORA-OPS-R066.4` | Test: `tests/api/test_bookmarks_served.py::test_refusals_return_before_any_data` (L3). |
| `ARBORA-OPS-R066.5` | Test: `tests/api/test_bookmarks_served.py::test_ingest_to_browser_search_relationships_and_export` (L3). |
| `ARBORA-OPS-R855.3.1` | `tests/api/test_trust_flag_notice.py::test_deprecation_event_notifies_reading_principals` (L3, loopback engine). |
| `ARBORA-OPS-R862` | Test: `tests/api/test_recommendation_gate_served.py::test_pass_surfaces_withheld_and_absent_block` (served, HTTP and MCP). It asserts one surfaced record and two blocked records. |
| `ARBORA-OPS-R863` | Test: `tests/api/test_decide_ops.py::test_approval_commits_once_and_scope_refusal_precedes_engine` (served). A reviewer outside scope makes zero engine calls. |
| `ARBORA-OPS-R864` | Test: `tests/api/test_retrieval_ops.py::test_bound_provider_only_and_zero_alternate_calls_on_refusal` (served). It varies provider and reasoning model independently. |
| `ARBORA-OPS-R865` | Test: `tests/api/test_write_back_served.py::test_approve_one_proposal_and_refuse_without_scope` (served). |
| `ARBORA-OPS-R866` | Test: `tests/fleet/test_tool_search_served.py::test_order_equals_sealed_record` (served over MCP). It asserts search order equals the record order and `UNAVAILABLE` on engine failure. Disclosure gate: `tests/fleet/test_tool_disclosure_gate_served.py::test_disclosed_tool_runs_and_undisclosed_tool_refuses_before_call` (served). The positive case runs a disclosed tool. The negative case asserts a refusal before the tool call. |
| `ARBORA-OPS-R867` | Test: `tests/test_autonomy_confirmation.py::test_irreversible_action_waits_for_approval` (served). The call is refused before approval and runs after it. |
| `ARBORA-OPS-R868` | Test: `tests/api/test_retrieval_ops.py::test_listing_toc_digest_equals_read_span_digest` (served). It asserts digest equality and the pass-through refusal. |
| `ARBORA-OPS-R869` | Test: `tests/api/test_generated_code_admission_gate.py::test_write_refuses_without_matching_admission` (served). It asserts both refusals and one admitted commit. |
| `ARBORA-OPS-R870` | Test: `tests/api/test_changeset_review_op.py::test_op_calls_decide_and_returns_the_record_digest` (served). |
| `ARBORA-OPS-R871` | Test: `tests/api/test_playbook_step_requires_decision.py::test_action_refuses_without_a_committed_record` (served). It also runs one admitted step. |
| `ARBORA-OPS-R872` | Test: `tests/api/test_certification_gate_served.py::test_each_attestation_case_refuses_without_effect` (served). `tests/api/test_run_attestation_gate_served.py::test_a_named_agent_declaring_no_skill_cannot_skip_the_gate` and `::test_an_unreadable_definition_refuses_the_source_unavailable` prove the skills come from the definition node. The exact current attestation admits the run. `tests/api/test_run_attestation_gate_served.py::test_agents_run_refuses_each_attestation_case_before_any_run` and `::test_agents_plan_run_refuses_before_the_plan_is_decided` drive the real `agents.run` and `agents.plan_run` handlers with declared `skills`, reading the attestation with the engine `DecisionEval` `certification` op (behind pin-lag). `tests/api/test_agents_certify_served.py::test_certify_stamps_the_verified_tenant_and_key_and_forwards_one_job` covers `agents.certify`. |
| `ARBORA-OPS-R873` | Test: `tests/control_plane/test_workflow_host_lazy_start.py::test_start_counter_zero_then_one` (served). Counter is 0 before first use, 1 after repeats, 0 after an unknown id. |
| `ARBORA-OPS-R874` | Test: `tests/control_plane/test_workflow_match_identity.py::test_entry_resolves_registered_record_and_unknown_refuses` (served). |
| `ARBORA-OPS-R875` | Test: `tests/api/test_certification_gate_served.py::test_breaking_stops_and_compatible_and_migrated_dispatch` (served). |
| `ARBORA-OPS-R876` | Test: `tests/api/test_loops_continuation_served.py::test_same_continuation_after_host_restart` (served). The host restarts between two reads. |
| `ARBORA-OPS-R877` | Test: `tests/a2a/test_team_coordination_served.py::test_unavailable_starts_team_available_keeps_primary_and_status_survives_restart` (served). |
| `ARBORA-OPS-R878` | Test: `tests/api/ops/test_models_list.py::test_lists_only_visible_profiles_over_http_and_mcp` runs the handler under two tenants and asserts a cross-tenant profile is absent. |
| `ARBORA-OPS-R879` | `tests/api/test_ops_hooks_served.py::test_hooks_install_uninstall_over_http_and_mcp` (L3). |
| `ARBORA-OPS-R880` | Test: `tests/api/test_query_federation.py::test_cross_source_report_served` (served HTTP and MCP, recorded engine). |
| `ARBORA-OPS-R881` | (planned) Test: `tests/api/test_artifact_ops_served.py::test_artifact_operations_serve_over_http_and_mcp` (L3). It creates, gets and refreshes an artifact and asserts each refusal. |
| `ARBORA-OPS-R882` | Test: `tests/api/test_agent_bus_served.py::test_send_receive_dispatch_over_medulla` runs `invoke` over HTTP and MCP with a loopback medulla engine. |
| `ARBORA-OPS-R883` | Test: `tests/api/test_retrieval_ops.py::test_agent_ref_is_taken_from_identity` calls the operations over HTTP and MCP against a recorded engine (served). |
| `ARBORA-OPS-R884` | Test: `tests/api/test_meetings_ops.py::test_summary_create_admits_context_and_commit` (L3) runs through the registry `invoke` with a loopback medulla and a recorded harness receipt. It asserts the denied-provider refusal makes zero medulla calls. |
| `ARBORA-OPS-R886` | Test: `tests/api/test_ingest_maintenance_served.py::test_maintenance_run_refuses_without_authorization_and_applies_admitted_actions` (L3, through the operation registry's `invoke` over HTTP and MCP with a recorded medulla engine). |
| `ARBORA-OPS-R887` | A served test calls the registry `invoke` over HTTP and MCP against a recorded medulla engine. It approves one proposal. It asserts the refusal passthrough for a missing approver. |
| `ARBORA-OPS-R888` | Test: `tests/api/test_access_request_ops.py::test_access_request_approval_needs_steward` (L3) runs through the registry `invoke` over HTTP and MCP against a loopback medulla engine. It asserts the grant after a steward approval and zero effects after a non-steward approval. |
| `ARBORA-OPS-R889` | Test: `tests/api/test_lineage_route.py::test_run_event_reaches_engine_under_caller_tenant` posts one event and reads the edge through `ask`. |
| `ARBORA-OPS-R890` | Test: `tests/pin_lag/test_host_ports_pin_lag.py::test_pinned_release_refuses_every_host_port_binding_naming_the_gap` (L2). The pinned release refuses UNAVAILABLE naming the missing `HostPorts` symbol; the real-path test runs the adapters against a structural double of the main shape. |
| `ARBORA-OPS-R890.1` | Test: `tests/pin_lag/test_host_ports_backends.py::test_approval_waiter_maps_the_run_task_to_its_inbox_item_by_plan_ref` (L2). The real-path test runs the service against a structural double of the main shape. |
| `ARBORA-OPS-R890.2` | Test: `tests/pin_lag/test_host_ports_backends.py::test_process_table_is_keyed_by_run_and_admitted` (L2). The real-path test runs the service against a structural double of the main shape. |
| `ARBORA-OPS-R890.3` | Test: `tests/pin_lag/test_host_ports_backends.py::test_summary_study_and_technique_services_reach_the_engine_as_the_run_principal` (L2). The real-path test runs the service against a structural double of the main shape. |
| `ARBORA-OPS-R890.4` | Test: `tests/pin_lag/test_host_ports_backends.py::test_run_trace_receipts_commit_with_the_run_fence` (L2). The real-path test runs the service against a structural double of the main shape. |
| `ARBORA-OPS-R890.5` | Test: `tests/pin_lag/test_host_ports_backends.py::test_confirm_admits_only_a_signed_grant` (L2). The real-path test runs the service against a structural double of the main shape. |
| `ARBORA-OPS-R890.6` | Test: `tests/pin_lag/test_host_ports_backends.py::test_composition_binds_each_port_that_has_a_backend` (L2). The real-path test runs the service against a structural double of the main shape. |
| `ARBORA-OPS-R891` | Test: `tests/test_usage_forwarding.py::test_step_usage_events_append_once_per_run` (L3). A loopback engine records the principal, tenant and batches. It asserts the field set and the batch split. It also asserts that a refusal leaves the run result unchanged. |
| `ARBORA-OPS-R893` | Test: `tests/gateway/test_credential_authority.py::test_exact_grant_only_and_refusals_write_receipts` (L3) over MCP through the multiplexer. |
| `ARBORA-OPS-R894` | Test: `tests/pin_lag/test_host_ports_pin_lag.py::test_pinned_release_refuses_every_host_port_binding_naming_the_gap` (L2). The pinned release refuses UNAVAILABLE naming the missing `HostPorts` symbol; the real-path test runs the adapters against a structural double of the main shape.  `tests/pin_lag/test_changeset_ports.py` (L2): submit and materialize through the door with a structural double of the source mount; one conflict is returned unchanged, then the retry is accepted; the gate runner validates the whole edit set before writing and refuses outside the sandbox backend. |
| `ARBORA-OPS-R895` | Test: `tests/api/test_meeting_summarize_served.py::test_summary_needs_final_receipt_and_admitted_provider` (L3). It asserts zero provider calls before finalization and for each admission refusal. |
| `ARBORA-OPS-R896.1` | Test: `tests/api/test_development_surface_served.py::test_artifact_questions_reach_registered_queries` (L3: HTTP and MCP, loopback engine). It asserts one engine call per question and no new operation ID. |
| `ARBORA-OPS-R896.2` | Test: `tests/api/test_development_surface_served.py::test_evolving_mode_needs_operator_approval` (L3: HTTP and MCP). It asserts that no approval leaves the mode unchanged. |
| `ARBORA-OPS-R896.3` | Test: `tests/api/test_development_surface_served.py::test_run_start_returns_run_id_and_refuses_reference_mode` (L3: HTTP and MCP). `::test_run_start_opens_the_delivery_under_the_engine_task_plan_record` asserts the `TaskPlan` question precedes `DeliveryOpen` and its record id is the dispatch decision. |
| `ARBORA-OPS-R896.4` | Test: `tests/api/test_development_surface_served.py::test_run_status_reports_evidence_and_hides_other_tenants` (L3). |
| `ARBORA-OPS-R896.5` | Test: `tests/api/test_development_surface_served.py::test_accept_opens_a_pull_request_and_never_writes_specs` (L3: HTTP and MCP). |
| `ARBORA-OPS-R896.6` | Test: `tests/api/test_development_surface_served.py::test_artifact_graph_drives_a_run_over_mcp` (L4). |
| `ARBORA-OPS-R896.7` | Test: `tests/api/test_delivery_ops_served.py::test_delivery_ops_read_and_steer_without_local_state` (L3: HTTP) and `::test_stop_and_answer_admit_only_a_human_principal`. |
| `ARBORA-OPS-R896.8` | Test: `tests/development/test_scm_intake_served.py::test_signed_event_reaches_delivery_feedback_and_bad_signature_refuses` (L3), `::test_replayed_and_stale_deliveries_are_refused_before_any_write`, `::test_polling_refuses_while_the_pinned_release_lacks_the_listing_contract` and `::test_polling_reads_only_quiet_proposals_with_the_stored_cursor`. |
| `ARBORA-OPS-R896.9` | Test: `tests/development/test_scm_intake_served.py::test_only_principals_with_source_write_are_stamped` (L3). |
| `ARBORA-OPS-R896.10` | Test: `tests/api/test_delivery_ops_served.py::test_arm_needs_owner_receipt_on_head_and_platform_never_merges` (L3: HTTP and MCP). |
| `ARBORA-OPS-R896.11` | Test: `tests/api/test_delivery_ops_served.py::test_delivery_writes_are_idempotent_and_uncertain_effects_reconcile` (L3). |
| `ARBORA-OPS-R896.12` | Test: `tests/development/test_assignments_served.py::test_assignments_reserve_lanes_and_keep_a_person_slot` (L3) and `tests/development/test_delivery_composition.py::test_run_start_reaches_the_lane_and_a_signed_event_is_stamped_with_production_bindings` (L4). |
| `ARBORA-OPS-R896.13` | Test: `tests/api/test_delivery_surface_served.py::test_delivery_runs_from_slice_to_merge_over_mcp` (L4). |
| `ARBORA-OPS-R022.2.6` | Test: `tests/api/test_schedule_ops.py::test_create_requires_loops_control_key_and_forwards_owner` (L1). (planned: the schedule ops files do not exist yet) |
| `ARBORA-OPS-R022.2.7` | Test: `tests/api/test_schedule_ops.py::test_delete_requires_step_up_and_owner` (L1). |
| `ARBORA-OPS-R022.2.8` | Test: `tests/api/test_schedule_ops.py::test_pause_and_resume_are_scoped_and_idempotent` (L1). |
| `ARBORA-OPS-R022.2.9` | Test: `tests/api/test_schedule_ops.py::test_runs_returns_engine_tick_history_unchanged` (L1). (planned: the named files do not exist yet) |
| `ARBORA-OPS-R022.2.10` | Test: `tests/api/test_schedule_served.py::test_scheduled_agent_run_fires_pauses_and_reports_over_mcp` (L4). |
| `ARBORA-OPS-R022.2.11` | Test: `tests/api/test_schedule_ops.py::test_exclusion_group_and_spacing_are_forwarded_and_engine_refusal_is_typed` (L1). (planned: the schedule ops files do not exist yet) |
| `ARBORA-OPS-R898` | Rollup closes when `.1` to `.8` are verified. Root test: `tests/api/test_process_ops_served.py::test_process_run_waits_for_approval_and_follows_branch` (L4). |
| `ARBORA-OPS-R898.1` | Test: `tests/api/test_process_ops.py::test_models_round_trip_engine_vectors` (L1). |
| `ARBORA-OPS-R898.2` | Test: `tests/api/test_process_ops.py::test_plan_returns_engine_plan_unchanged` (L1). |
| `ARBORA-OPS-R898.3` | Test: `tests/processes/test_run_plan.py::test_agent_steps_take_bound_prompt_text` (L1). |
| `ARBORA-OPS-R898.4` | Test: `tests/processes/test_approvals.py::test_decide_resolves_one_pending_wait_once` (L1). |
| `ARBORA-OPS-R898.5` | Test: `tests/api/test_process_ops.py::test_run_binds_ports_and_starts_admitted_plan` (L2). |
| `ARBORA-OPS-R898.6` | Test: `tests/api/test_process_ops.py::test_refusals_map_to_stable_codes` (L1). |
| `ARBORA-OPS-R898.7` | Test: `tests/processes/test_approvals.py::test_journal_cites_plan_verdicts_and_approver` (L1). |
| `ARBORA-OPS-R898.8` | Test: `tests/api/test_process_ops_served.py::test_process_run_waits_for_approval_and_follows_branch` (L4). |
| `ARBORA-OPS-R899` | Root test: `tests/messaging/test_voice_prompts.py::test_voice_note_turn_runs_on_the_transcript` (L2), and every child binds its test. |
| `ARBORA-OPS-R899.1` | Test: `tests/modality/test_modality_seam.py::test_other_modalities_plug_into_the_same_seam` (L1), `tests/modality/test_modality_seam.py::test_text_and_audio_compose_and_the_provider_is_cached` (L1). |
| `ARBORA-OPS-R899.2` | Test: `tests/modality/test_modality_seam.py::test_audio_is_transcribed_by_the_capability_found_by_contract` (L1), `tests/modality/test_modality_seam.py::test_capability_discovery_is_by_contract_not_server_name` (L1), `tests/modality/test_modality_seam.py::test_native_fleet_uses_the_governed_find_and_act_verbs` (L2). |
| `ARBORA-OPS-R899.3` | Test: `tests/modality/test_modality_seam.py::test_unreachable_or_refusing_capability_is_a_typed_refusal` (L1), `tests/modality/test_modality_seam.py::test_size_and_duration_limits_refuse_before_any_fleet_call` (L1), `tests/modality/test_entry_points.py::test_a2a_jsonrpc_error_names_the_modality_refusal` (L1), `tests/modality/test_entry_points.py::test_agents_run_maps_a_modality_refusal_to_a_typed_operation_refusal` (L1). |
| `ARBORA-OPS-R899.4` | Test: `tests/messaging/test_voice_prompts.py::test_voice_note_turn_runs_on_the_transcript` (L2), `tests/messaging/test_voice_prompts.py::test_voice_note_without_a_transcriber_gets_a_typed_reply` (L2), `tests/messaging/test_voice_prompts.py::test_declared_size_over_the_limit_refuses_before_download` (L1), `tests/messaging/test_voice_prompts.py::test_unlisted_sender_audio_is_never_downloaded` (L2). |
| `ARBORA-OPS-R899.5` | Test: `tests/modality/test_entry_points.py::test_a2a_audio_part_runs_the_harness_on_the_transcript` (L2), `tests/modality/test_entry_points.py::test_a2a_audio_without_a_capability_refuses_typed_before_dispatch` (L2), `tests/modality/test_entry_points.py::test_a2a_message_model_keeps_text_bounds_and_takes_media` (L1), `tests/modality/test_entry_points.py::test_a2a_refuses_a_part_no_handler_reads` (L2), `tests/modality/test_entry_points.py::test_fleet_agent_history_media_becomes_transcript_text` (L2). |
| `ARBORA-OPS-R899.6` | Test: `tests/modality/test_modality_seam.py::test_provenance_links_the_transcript_to_its_audio` (L1). |
| `ARBORA-OPS-R899.7` | Test: `tests/modality/test_entry_points.py::test_webui_dictation_transcribes_through_the_seam_without_provenance` (L2). |
| `ARBORA-OPS-R900` | Test: `tests/agent_runs/test_run_status_canonical.py::test_status_comes_from_the_canonical_state_and_unknown_is_refused`, `::test_each_canonical_status_is_accepted`, `::test_no_literal_status_tuple_remains` (L1 or L2, planned). |
| `ARBORA-OPS-R901` | Test: `tests/api/test_plan_lease_machine.py::test_legal_edge` (one id per edge), `::test_every_illegal_pair_is_refused`, `::test_second_confirm_is_plan_consumed_and_late_confirm_is_plan_expired`, `::test_served_preview_confirm_runs_through_the_machine`, `::test_the_table_is_exactly_the_designed_edges`, `::test_the_initial_state_the_terminals_and_reachability`, `::test_the_wire_values_are_unchanged` (L1 to L3, planned). |
| `ARBORA-OPS-R902` | Test: `tests/work_items/test_commit_refusal.py::test_illegal_commit_surfaces_the_typed_refusal`, `::test_commit_outcome_maps_to_the_enum`, `::test_terminal_item_commit_is_noop_derived_from_refusal` (L1 or L2, planned). |
| `ARBORA-OPS-R903` | Test: `tests/ontology/test_plan_lease_description.py::test_classes_roll_up_to_the_core_classes` (L1 or L2, planned). |
| `ARBORA-OPS-R904` | Test: Rollup closes when `.1` and `.2` pass. Root test: `tests/api/test_browser_graph_map.py::test_every_mapped_operation_exists_in_the_registry_with_the_scope_named` (L2). |
| `ARBORA-OPS-R904.1` | Test: `tests/api/test_browser_graph_map.py::test_degraded_graphs_and_truncation_pass_through` and `tests/api/test_browser_graph_map.py::test_uql_parse_error_lists_expected_tokens` (L2). |
| `ARBORA-OPS-R904.2` | Test: `tests/api/test_browser_graph_map.py::test_each_view_text_parses_with_the_engine_grammar_and_returns_the_expected_columns` (L3). |
| `ARBORA-OPS-R906` | Test: `tests/api/test_documents_ops.py::test_sdd_documents_read_through_source_operations`, `tests/api/test_documents_ops.py::test_sdd_never_reads_the_host_disk` and `tests/api/test_documents_ops.py::test_kb_articles_list_get_and_search` (L2).
| `ARBORA-OPS-R907` | Test: `tests/api/test_ops_config_set.py::test_set_needs_step_up_and_audits`, `tests/api/test_ops_config_set.py::test_secret_status_returns_presence_only` and `tests/api/test_models_list.py::test_non_admin_session_lists_chat_models` (L2).
| `ARBORA-OPS-R908` | Test: `tests/api/test_ontology_object_ops.py::test_search_compiles_to_uql_and_returns_objects`, `tests/api/test_ontology_object_ops.py::test_edit_and_revert_go_through_governed_change` and `tests/api/test_ontology_object_ops.py::test_apply_action_requires_plan_confirmation` and `tests/api/test_ontology_object_ops.py::test_function_invoke_runs_only_a_marked_operation_through_the_pipeline` (L2).
| `ARBORA-OPS-R909` | Test: `tests/api/test_chats_ops.py::test_chat_rows_are_scoped_to_the_caller`, `tests/api/test_chats_ops.py::test_stale_revision_is_refused` and `tests/api/test_chats_ops.py::test_other_subject_chat_is_not_found` (L2).
| `ARBORA-OPS-R910` | Test: `tests/api/test_workspace_files.py::test_dotdot_and_symlink_escape_are_refused`, `tests/api/test_workspace_files.py::test_write_conflict_on_stale_modified_at` and `tests/api/test_workspace_files.py::test_size_limit_is_refused` (L2).
| `ARBORA-OPS-R911` | Test: `tests/api/test_atlas_ops.py::test_mapping_approve_needs_current_digest_and_plan_confirmation`, `tests/api/test_atlas_ops.py::test_credentials_are_references_only` and `tests/api/test_atlas_ops.py::test_a_pinned_engine_without_the_method_refuses_naming_it` and `tests/api/test_atlas_ops.py::test_discover_returns_a_job_id` (L2).
| `ARBORA-OPS-R912` | Test: `tests/api/test_agent_library_ops.py::test_create_update_delete_with_revision_conflict`, `tests/api/test_prompt_ops.py::test_rollback_appends_a_version_and_diff_matches` and `tests/api/test_goal_ops.py::test_cancel_goal_uses_the_run_machine` (L2).
| `ARBORA-OPS-R913` | Test: `tests/api/test_fleet_admin_ops.py::test_register_server_needs_plan_confirmation_and_hides_secret_values`, `tests/api/test_command_ops.py::test_commands_are_exactly_the_served_operations` and `tests/api/test_workflow_ops.py::test_run_returns_a_run_id_in_the_run_machine` (L2). | (planned: the named files do not exist yet)
| `ARBORA-OPS-R914` | Test: `tests/api/test_ecosystem_widget_ops.py::test_each_widget_projects_rows_from_its_connector_call`, `tests/api/test_ecosystem_widget_ops.py::test_down_connector_gives_degraded_cached_rows` and `tests/api/test_media_transcribe.py::test_blob_ref_goes_to_transcription` (L2). |
| `ARBORA-OPS-R844.2` | Test: `tests/test_served_operation_api.py::test_node_and_batch_writes_mask_secret_bearing_properties` (L2). |
| `ARBORA-OPS-R007.3` | Test: `tests/api/test_require_plan.py::test_require_plan_previews_a_write_fleet_call_and_executes_once_under_the_plan` (L3; HTTP and MCP). (planned) |
| `ARBORA-OPS-R915` | Test: `tests/api/test_presence_ops_served.py::test_presence_serves_one_snapshot_at_a_bounded_interval` (L3: HTTP and MCP). |
| `ARBORA-OPS-R916` | Test: `tests/api/test_activity_ops_served.py::test_activity_serves_run_trace_facts_with_cursor_and_refuses_unrecorded` (L3: HTTP and MCP). |
| `ARBORA-OPS-R022.2.12` | Test: `tests/api/test_schedule_ops.py::test_role_target_inherits_binding_budget_and_group` (planned, L1). |
| `ARBORA-OPS-R917` | Roll-up of its children. |
| `ARBORA-OPS-R917.1` | Test: `tests/api/test_role_ops.py::test_templates_list_reads_engine_library_and_fails_closed` (planned, L1). |
| `ARBORA-OPS-R917.2` | Test: `tests/api/test_role_ops.py::test_instance_binds_template_to_profile_and_refuses_widening` (planned, L1). |
| `ARBORA-OPS-R917.3` | Test: `tests/test_native_run_admission.py::test_role_run_refuses_missing_profile_and_narrows_tools` (planned, L1). |
| `ARBORA-OPS-R917.4` | Test: `tests/api/test_role_served.py::test_one_template_two_tenants_isolated_profiles` (planned, L1). |
| `ARBORA-OPS-R918` | Roll-up of its children. |
| `ARBORA-OPS-R918.1` | Test: `tests/api/test_approvals_ops.py::test_list_filters_by_gate_class_and_approver_role` (L1). |
| `ARBORA-OPS-R918.2` | Test: `tests/api/test_gate_class.py::test_engine_answer_sets_class_roles_expiry_and_default_is_strict` (L1). |
| `ARBORA-OPS-R918.3` | Test: `tests/api/test_approvals_ops.py::test_decide_refuses_self_approval_and_records_provenance` (L1). |
| `ARBORA-OPS-R918.4` | Test: `tests/api/test_approvals_ops.py::test_expired_item_refuses_consume_and_lists_expired` (L1). |
| `ARBORA-OPS-R918.5` | Test: `tests/fleet/test_approval_notifier.py::test_digest_read_counts_by_class_and_has_no_effects` (L1). |
| `ARBORA-OPS-R918.5.1` | Test: `tests/fleet/test_approval_notifier.py::test_digest_send_delivers_one_notice_per_owner_and_refuses_without_a_channel` (L1). |
| `ARBORA-OPS-R918.6` | Test: `tests/fleet/test_approval_notifier.py::test_notice_per_approver_without_preview_and_retries_from_outbox` (L1). |
| `ARBORA-OPS-R918.7` | Test: `tests/api/test_approvals_served.py::test_proposal_to_decision_runs_once_and_refusals_run_nothing` (L1). |
| `ARBORA-OPS-R919` | Roll-up of its children. |
| `ARBORA-OPS-R919.1` | Test: `tests/test_model_route.py::test_local_route_default_and_unreachable_refuses_without_silent_fallback` (planned, L1). |
| `ARBORA-OPS-R919.2` | Test: `tests/test_model_route.py::test_escalation_requires_policy_and_is_traced` (planned, L1). |
| `ARBORA-OPS-R919.3` | Test: `tests/api/test_role_served.py::test_engine_operations_are_allowlisted_and_counted_in_trace` (planned, L1). |
| `ARBORA-OPS-R920` | Roll-up of its children. |
| `ARBORA-OPS-R920.1` | Test: `tests/api/test_decision_evidence_served.py::test_decision_list_pages_filters_and_isolates_tenants` (planned, L3: HTTP and MCP, recorded engine) |
| `ARBORA-OPS-R920.2` | Test: `tests/api/test_decision_evidence_served.py::test_provenance_returns_facts_at_used_revision_and_hides_other_tenants` (planned, L3) |
| `ARBORA-OPS-R920.3` | Test: `tests/api/test_decision_evidence_served.py::test_why_not_is_bounded_and_refuses_retired_inputs` (planned, L3) |
| `ARBORA-OPS-R920.4` | Test: `tests/api/test_decision_evidence_served.py::test_decision_evidence_journey_over_mcp_and_http` (planned, L3) |
| `ARBORA-OPS-R921` | Roll-up of its children. |
| `ARBORA-OPS-R921.1` | Test: `tests/api/test_catalog_ops_served.py::test_browse_counts_kinds_and_hides_unreadable_assets` (planned, L3) |
| `ARBORA-OPS-R921.2` | Test: `tests/api/test_catalog_ops_served.py::test_search_passes_engine_ranking_and_too_long_refusal` (planned, L3) |
| `ARBORA-OPS-R921.3` | Test: `tests/api/test_catalog_ops_served.py::test_get_returns_detail_and_refuses_unreadable_with_asset_not_found` (planned, L3) |
| `ARBORA-OPS-R921.4` | Test: `tests/api/test_catalog_ops_served.py::test_catalog_journey_over_mcp` (planned, L3) |
| `ARBORA-OPS-R861.10` | Test: `tests/api/test_dashboard_ops_served.py::test_access_read_shows_grants_only_to_owner_and_editor` (planned, L3) |
| `ARBORA-OPS-R922` | Test: `tests/api/test_web_route_map.py::test_every_pending_route_names_a_registered_operation_or_a_named_retirement` (planned, L2) |
| `ARBORA-OPS-R922.1` | Test: `tests/api/test_ontology_object_ops.py::test_interfaces_refuse_unavailable_until_the_engine_marks_them` (L2) |
| `ARBORA-OPS-R922.2` | Test: `tests/api/test_models_list.py::test_get_returns_secret_references_and_never_values` (planned, L2) |
| `ARBORA-OPS-R922.3` | Test: `tests/api/test_atlas_ops.py::test_runs_are_listed_read_and_cancelled_through_the_run_records` (L2) |
| `ARBORA-OPS-R922.4` | Test: `tests/api/test_prompt_ops.py::test_active_prompt_resolves_the_session_agent_and_truncates` (planned, L2) |
| `ARBORA-OPS-R915.1` | Test: `tests/api/test_city_presence_state_served.py::test_snapshot_is_revisioned_tenant_scoped_and_heartbeat_is_subject_bound` (L3; HTTP and MCP). |
| `ARBORA-OPS-R915.2` | Test: `tests/api/test_city_presence_state_served.py::test_heartbeat_carries_activity_and_snapshot_marks_self` (L3; HTTP and MCP). (planned) |
| `ARBORA-OPS-R950` | Test: `tests/api/test_knowledge_flag_ops.py::test_raise_resolve_get_list_over_http_and_mcp_with_denied_grant` (L3). |
| `ARBORA-OPS-R950.1` | Test: `tests/mcp_server/test_native_knowledge_tools.py::test_each_tool_calls_its_served_operation_through_act` (L2). |
| `ARBORA-OPS-R951` | Test: `tests/api/test_knowledge_curation_ops.py::test_inputs_propose_status_metrics_and_contradiction_codes_pass_through` (L3). |
| `ARBORA-OPS-R952` | Test: `tests/api/test_skills_friction_ops.py::test_report_group_transition_and_approval_grant` (L3). |
| `ARBORA-OPS-R953` | Test: `tests/api/test_skills_telemetry_ingest.py::test_otlp_logs_map_to_invocations_and_unknown_attribute_refuses_all` and `tests/api/test_skills_telemetry_ingest.py::test_logs_route_drives_the_same_op_with_the_same_closed_list` (L3). |
| `ARBORA-OPS-R954` | Test: `tests/api/test_skills_discovery_ops.py::test_measures_rank_find_peers_and_small_cohort_refusal` (L3). |
| `ARBORA-OPS-R955` | Test: `tests/api/test_skills_eval_ops.py::test_case_report_and_calibrate_forward_the_new_eval_ops` (planned) (L3). |
| `ARBORA-OPS-R956` | Test: `tests/api/test_skills_eval_ops.py::test_ablation_record_and_canary_verdict_pass_through` (planned) (L3). |
| `ARBORA-OPS-R957` | Test: `tests/api/test_skills_tier_ops.py::test_promote_by_tier_grant_and_persona_reads` (L3). |
| `ARBORA-OPS-R958` | Test: `tests/knowledge/test_curator_scheduler.py::test_due_tick_claims_lease_and_starts_the_agent_and_not_due_does_nothing` (L3), `tests/knowledge/test_curator_host_start.py::test_host_scheduler_ticks_on_the_injected_clock_and_claims_the_lease` (L3). |
| `ARBORA-OPS-R857.3` | Test: `tests/api/test_sparql_protocol.py::test_graph_store_round_trips_each_media_type` (planned, L3) |
| `ARBORA-OPS-R857.4` | Test: `tests/api/test_sparql_protocol.py::test_graph_store_refusals_use_engine_codes` (planned, L3) |
| `ARBORA-OPS-R857.5` | Test: `tests/api/test_sparql_protocol.py::test_turtle_put_then_jsonld_get` (planned, L3) |
| `ARBORA-OPS-R923` | Test: `tests/api/test_bundle_ops_served.py::test_export_download_upload_import_between_tenants` (planned, L3) |
| `ARBORA-OPS-R923.1` | Test: `tests/api/test_bundle_ops_served.py::test_params_round_trip_and_reject_unknown_fields` (planned, L3) |
| `ARBORA-OPS-R923.2` | Test: `tests/api/test_bundle_ops_served.py::test_routes_stream_chunks_and_import_needs_an_approved_plan` (planned, L3) |
| `ARBORA-OPS-R923.3` | Test: `tests/api/test_bundle_ops_served.py::test_refusals_and_foreign_ref_is_indistinguishable_from_absent` (planned, L3) |
| `ARBORA-OPS-R923.4` | Test: `tests/api/test_bundle_ops_served.py::test_export_download_upload_import_between_tenants` (planned, L3) |
| `ARBORA-OPS-R924` | Test: `tests/api/test_discover_guided_served.py::test_served_discover_sends_equal_seeded_requests_over_http_and_mcp` (served, HTTP and MCP; the generated op is `eg.ingestion.Discover`, a service-only operation) |
| `ARBORA-OPS-R924.1` | Test: `tests/api/test_discover_guided_served.py::test_older_contract_refuses_unavailable_and_codes_pass_through` (planned, L3) |
| `ARBORA-OPS-R924.2` | Test: `tests/api/test_discover_guided_served.py::test_served_discover_sends_equal_seeded_requests_over_http_and_mcp` (served, HTTP and MCP; the generated op is `eg.ingestion.Discover`, a service-only operation) |

ARBORA-OPS-R021.4.8.3 is proven by `tests/api/test_execution_step_machine.py::test_step_legal_edge_succeeds`, `::test_step_every_illegal_pair_is_refused_and_the_status_is_unchanged` and `::test_only_the_step_transition_writes_the_status_field` (L1).
| `ARBORA-OPS-R959` | Test: `tests/gateway/test_inventory_hot_path.py::test_served_build_twice_from_one_snapshot_writes_identical_records`. (planned, L2) |
| `ARBORA-OPS-R959.1` | Test: `tests/api/test_fleet_caller_shared.py::test_research_and_inventory_import_one_fleet_caller`. (planned, L2) |
| `ARBORA-OPS-R959.2` | Test: `tests/inventory/test_build_records.py::test_same_hosts_and_snapshot_give_byte_identical_records`, `::test_host_order_and_probe_order_do_not_change_bytes`, `::test_timestamps_appear_only_in_observed_at`, `::test_identity_conflict_refuses`, `::test_duplicate_machine_refuses`, `::test_component_ids_use_the_natural_key_order`. (planned, L2) |
| `ARBORA-OPS-R959.3` | Test: `tests/inventory/test_snapshot.py::test_bundle_round_trips_with_stable_bytes`, `::test_each_invalid_reason_refuses_snapshot_invalid`. (planned, L2) |
| `ARBORA-OPS-R959.4` | Test: `tests/inventory/test_probes.py::test_probes_call_the_named_tools_with_the_named_arguments`, `::test_missing_connector_refuses_before_any_call`, `::test_unreachable_host_refuses_unless_allowed`, `::test_invalid_payload_refuses_probe_shape_invalid`. (planned, L2) |
| `ARBORA-OPS-R959.5` | Test: `tests/inventory/test_lifecycle_evidence.py::test_each_edge_fires_from_its_evidence`, `::test_cordoned_node_drains_an_active_machine`, `::test_a_healthy_first_seen_machine_becomes_active_in_one_build`, `::test_no_writer_sets_a_state_outside_lifecycle_step`. (planned, L2) |
| `ARBORA-OPS-R959.6` | Test: `tests/api/test_inventory_ops.py::test_build_params_schema_bounds_and_extra_fields`, `::test_build_refuses_each_code_with_its_detail`, `::test_replay_makes_no_fleet_call`. (planned, L2) |
| `ARBORA-OPS-R959.7` | Test: `tests/inventory/test_ingest_writer.py::test_one_reconcile_changeset_carries_every_entity_and_relationship`, `::test_a_missing_mapping_refuses_mapping_undeclared`, `::test_an_empty_record_set_refuses`. (planned, L2) |
| `ARBORA-OPS-R959.8` | Test: `tests/inventory/test_cli.py::test_replay_build_runs_with_sockets_disabled`, `::test_live_build_without_replay_is_refused`, `::test_cli_and_served_build_produce_identical_records`. (planned, L2) |
| `ARBORA-OPS-R959.9` | Test: `tests/inventory/test_describe_render.py::test_render_matches_the_golden_file`, `::test_render_is_a_pure_function_of_the_facts`, `::test_empty_sections_say_none_recorded`. (planned, L2) |
| `ARBORA-OPS-R959.10` | Test: `tests/api/test_inventory_ops.py::test_registry_lists_both_operations_with_their_scopes`. (planned, L2) |
| `ARBORA-OPS-R959.11` | Test: `tests/api/test_inventory_ops.py::test_describe_sends_one_validated_query_and_renders`, `::test_describe_refuses_unknown_machine_and_bad_values`. (planned, L2) |
| `ARBORA-OPS-R959.12` | Test: `tests/gateway/test_inventory_hot_path.py::test_served_build_twice_from_one_snapshot_writes_identical_records` and `::test_served_describe_matches_the_golden_file`. (planned, L2) |
| `ARBORA-OPS-R916.1` | Test: `tests/api/test_activity_ops_served.py::test_activity_entries_carry_tool_server_outcome_and_duration` (L3). (planned) |
| `ARBORA-OPS-R959.13` | Test: `tests/inventory/test_observations.py::test_bundle_maps_disk_load_fans_and_temperature_and_omits_missing_fields` (L1). (planned) |
| `ARBORA-OPS-R960` | Test: `tests/api/test_observer_events_served.py::test_each_producer_appears_in_events_list` (L3). (planned) |
| `ARBORA-OPS-R960.1` | Test: `tests/api/test_observer_events_served.py::test_events_list_pages_filters_and_passes_cursor_expired` (L3). (planned) |
| `ARBORA-OPS-R960.2` | Test: `tests/observer/test_emit.py::test_emit_never_blocks_drops_when_full_and_drains_in_order` (L1). (planned) |
| `ARBORA-OPS-R960.3` | Test: `tests/observer/test_producers.py::test_admission_emits_admitted_refused_and_rate_limited` (L2). (planned) |
| `ARBORA-OPS-R960.4` | Test: `tests/observer/test_machines.py::test_release_gate_every_edge_and_every_illegal_pair` (L1). (planned) |
| `ARBORA-OPS-R960.5` | Test: `tests/observer/test_producers.py::test_a_pipeline_status_change_emits_one_ci_gate_event` (L1). (planned) |
| `ARBORA-OPS-R960.6` | Test: `tests/observer/test_producers.py::test_alert_intake_emits_firing_and_resolved_with_severity` (L1). (planned) |
| `ARBORA-OPS-R960.7` | Test: `tests/observer/test_producers.py::test_security_verdicts_and_refusals_emit_security_audit` (L1). (planned) |
| `ARBORA-OPS-R960.8` | Test: `tests/observer/test_machines.py::test_remediation_every_edge_and_every_illegal_pair` (L1). (planned) |
| `ARBORA-OPS-R960.9` | Test: `tests/observer/test_producers.py::test_proposal_stage_changes_emit_engine_stages` (L1). (planned) |
| `ARBORA-OPS-R960.10` | Test: `tests/observer/test_producers.py::test_a2a_state_changes_emit_handoff_events` (L2). (planned) |
| `ARBORA-OPS-R960.11` | Test: `tests/observer/test_producers.py::test_sandbox_spawn_and_exit_emit_started_and_finished` (L1). (planned) |
| `ARBORA-OPS-R960.12` | Test: `tests/api/test_observer_events_served.py::test_each_producer_appears_in_events_list` (L3). (planned) |
| `ARBORA-OPS-R961` | Test: `tests/api/test_inventory_ops.py::test_machines_list_pages_by_iri_with_lifecycle_parts_and_newest_observation` (L2). (planned) |
| `ARBORA-OPS-R962` | Test: `tests/api/test_evolution_proposals_decide.py::test_decide_previews_checks_digest_and_records_the_review` (L3; HTTP and MCP). (planned) |
| `ARBORA-OPS-R963` | Test: `tests/api/test_inventory_ops.py::test_machines_list_carries_capacity_and_site_or_null` (planned) |
| `ARBORA-OPS-R964` | Test: `tests/api/test_ops_tenants_graphs.py::test_graphs_list_serves_iri_lifecycle_provisioning_objective_and_commons` (planned) |
| `ARBORA-OPS-R965` | Test: `tests/api/test_ops_tenants_graphs.py::test_modules_group_class_counts_by_owning_module_and_hide_foreign_graphs` (planned) |
| `ARBORA-OPS-R966` | Test: `tests/api/test_evolution_ops.py::test_schedules_list_items_carry_agent_state_and_budgets` (planned) |
| `ARBORA-OPS-R967` | Test: `tests/api/test_agents_ops.py::test_task_list_and_get_share_one_closed_record_with_state_vocabulary` (planned) |
| `ARBORA-OPS-R968` | Test: `tests/api/test_agent_library_ops.py::test_entry_carries_pack_id_and_unknown_pack_is_refused` (planned) |
| `ARBORA-OPS-R969` | Test: `tests/api/test_skills_eval_ops.py::test_report_scoped_to_agent_returns_score_and_sample_count` (planned) |
| `ARBORA-OPS-R970` | Test: `tests/api/test_graph_nodes_ops.py::test_nodes_carry_provenance_source_and_stats_group_by_source` (planned) |
| `ARBORA-OPS-R971` | Test: `tests/api/test_ingest_ops.py::test_job_records_carry_closed_state_kind_and_times` (planned) |
| `ARBORA-OPS-R972` | Test: `tests/api/test_ingest_ops.py::test_drift_class_vocabulary_and_quarantine_list_carry_reason_without_payload` (planned) |
| `ARBORA-OPS-R973` | Test: `tests/api/test_fleet_ops.py::test_status_entries_carry_desired_status_from_control_plane` (planned) |
| `ARBORA-OPS-R974` | Test: `tests/api/test_runs_ops.py::test_runs_get_carries_budget_and_usage_or_null` (planned) |
| `ARBORA-OPS-R975` | Test: `tests/api/test_a2a_peers.py::test_peer_list_and_handoff_event_carry_peer_tenant` (planned) |
| `ARBORA-OPS-R976` | Test: `tests/api/test_observer_events_served.py::test_query_event_attrs_carry_sources_and_coverage` (planned) |
| `ARBORA-OPS-R977` | Test: `tests/api/test_incidents_ops.py::test_incidents_list_maps_severity_and_filters_by_state` (planned) |
| PT-1 | ARBORA-OPS-R978 | `tests/api/test_sparql_protocol_named_graphs_served.py::test_each_graph_store_verb_addresses_one_named_graph` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-2 | ARBORA-OPS-R978.1 | `tests/api/test_sparql_protocol.py::test_graph_parameter_selects_exactly_one_target_and_preserves_the_iri` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-3 | ARBORA-OPS-R978.2 | `tests/api/test_sparql_protocol.py::test_one_handler_serves_default_and_named_graph_targets` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-4 | ARBORA-OPS-R978.3 | `tests/api/test_sparql_protocol_named_graphs_served.py::test_each_graph_store_verb_addresses_one_named_graph` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| `ARBORA-OPS-R979` | Test: `tests/api/test_bookmarks_served.py::test_text_query_is_forwarded_and_exclusive_with_the_embedding` (planned) |
| `ARBORA-OPS-R980` | Test: `tests/api/test_meetings_served.py::test_transcript_page_carries_transcript_and_context_revisions` (planned) |
| `ARBORA-OPS-R981` | Test: `tests/api/test_evolution_served.py::test_proposal_rows_carry_runs_traces_progress_and_metric_keys` (planned) |
| `ARBORA-OPS-R982` | Test: `tests/api/test_usage_index_served.py::test_answer_carries_accounting_version_interval_coverage_and_pages` (planned) |
| `ARBORA-OPS-R983` | Test: `tests/api/test_usage_index_served.py::test_usage_limits_forward_positive_finite_values_or_refuse_unavailable` (planned) |
| `ARBORA-OPS-R984` | Test: `tests/api/test_semantic_bindings_served.py::test_list_bind_and_unbind_forward_semantic_index_ops_and_read_back` (planned) |
| `ARBORA-OPS-R985` | Test: `tests/api/test_design_ops.py::test_agents_are_path_discovered_with_admitted_sequence_and_artifacts_are_caller_scoped` (planned) |
| `ARBORA-OPS-R986` | Test: `tests/api/test_code_explanations_ops.py::test_explanation_and_notes_forward_engine_reads_and_refuse_stale_revisions` (planned) |
| `ARBORA-OPS-R987` | Test: `tests/api/test_code_intelligence_ops.py::test_code_methods_are_read_only_and_found_by_intent` (new) |
| `ARBORA-OPS-R988` | Satisfied only when every child is satisfied. Root journey: `tests/api/test_document_intelligence_ops.py::test_document_questions_are_answered_through_the_door` (planned). |
| `ARBORA-OPS-R988.1` | Test: `tests/api/test_ontology_portable_ops.py::test_import_converts_then_admits_and_export_returns_the_loss_report` (planned). |
| `ARBORA-OPS-R988.2` | Test: `tests/api/test_document_intelligence_ops.py::test_modelling_methods_are_listed_and_pass_codes_through` (planned). |
| `ARBORA-OPS-R988.3` | Test: `tests/api/test_document_intelligence_ops.py::test_why_resolves_a_fact_to_explain_fact_with_source_spans` (planned). |
| `ARBORA-OPS-R988.4` | Test: `tests/api/test_document_intelligence_ops.py::test_drain_control_and_link_revocation_preview_first_and_pass_refusals_through` (planned). |
| `ARBORA-OPS-R988.6` | Test: `tests/api/test_document_intelligence_ops.py::test_document_questions_are_answered_through_the_door` (planned). |

## Client task, activity and push rows (R989, R990)

| Row | Test |
|---|---|
| `ARBORA-OPS-R989` | Test: `tests/api/test_agent_task_types.py::test_task_list_answers_a_closed_page` (planned). A stub A2A service serves two owned tasks over two pages; the result validates against `TaskListResult` and an unknown field fails. |
| `ARBORA-OPS-R989.1` | Test: `tests/api/test_agent_task_types.py::test_task_get_answers_one_record_or_not_found` (planned). An absent task and another principal's task both refuse `NOT_FOUND` with equal details. |
| `ARBORA-OPS-R989.2` | Test: `tests/api/test_agent_task_types.py::test_task_cancel_answers_the_record_and_repeats_unchanged` (planned). The cancel answers `state: failed`, `error_code: CANCELED`; a second cancel answers the same record. |
| `ARBORA-OPS-R989.3` | Test: `tests/api/test_agent_task_types.py::test_openapi_names_closed_task_schemas` (planned). The served OpenAPI names the six components with `additionalProperties: false` and the three operations reference them. |
| `ARBORA-OPS-R990` | Test: `tests/api/test_activity_ops.py::test_feed_merges_owned_tasks_and_elevations_after_cursor` (planned). Universe: three owned tasks, one foreign task, two visible elevations; the feed holds five items in key order, the foreign task never appears, and paging with the cursor skips none. |
| `ARBORA-OPS-R990.1` | Test: `tests/api/test_activity_ops.py::test_push_register_is_idempotent_and_refuses_private_endpoints` (planned). A loopback endpoint refuses `EGRESS_DENIED`; a short `auth` refuses `INVALID_ARGUMENT`; re-registering answers the same id; the eleventh refuses `LOAD_CAP_EXCEEDED`. |
| `ARBORA-OPS-R990.2` | Test: `tests/api/test_activity_ops.py::test_push_unregister_answers_removed_and_repeats_unchanged` (planned). |
| `ARBORA-OPS-R990.3` | Test: `tests/activity/test_push_notifier.py::test_state_change_sends_payload_free_push_and_prunes_gone` (planned). A fake push service answers `201` for one subscription and `410` for another; the send has an empty body, the `410` subscription is removed, and unset VAPID settings send nothing. |

## Failure modes

| Row | Invalid input | Missing dependency | Concurrency or race | Partial failure | Retry and idempotency | Timeout or limit | Authz boundary | Upgrade, migration, rollback |
|---|---|---|---|---|---|---|---|---|
| `ARBORA-OPS-R987` | n/a: typed-input | n/a: generated-registry | n/a: read-only | n/a: read-only | n/a: read-only | n/a: read-only | ARBORA-OPS-R987 | n/a: generated-registry |
| `ARBORA-OPS-R988` | n/a: typed-input | n/a: generated-registry | n/a: engine-owned | n/a: engine-owned | n/a: engine-owned | n/a: engine-owned | ARBORA-OPS-R988 | n/a: generated-registry |
| `ARBORA-OPS-R988.1` | n/a: typed-input | n/a: generated-registry | n/a: engine-owned | n/a: engine-owned | n/a: engine-owned | n/a: engine-owned | ARBORA-OPS-R988.1 | n/a: generated-registry |
| `ARBORA-OPS-R988.2` | n/a: typed-input | n/a: generated-registry | n/a: engine-owned | n/a: engine-owned | n/a: engine-owned | n/a: engine-owned | ARBORA-OPS-R988.2 | n/a: generated-registry |
| `ARBORA-OPS-R988.3` | n/a: typed-input | n/a: generated-registry | n/a: engine-owned | n/a: engine-owned | n/a: engine-owned | n/a: engine-owned | ARBORA-OPS-R988.3 | n/a: generated-registry |
| `ARBORA-OPS-R988.4` | n/a: typed-input | n/a: generated-registry | n/a: engine-owned | n/a: engine-owned | n/a: engine-owned | n/a: engine-owned | ARBORA-OPS-R988.4 | n/a: generated-registry |
| `ARBORA-OPS-R988.6` | n/a: typed-input | n/a: generated-registry | n/a: engine-owned | n/a: engine-owned | n/a: engine-owned | n/a: engine-owned | ARBORA-OPS-R988.6 | n/a: generated-registry |
| `ARBORA-OPS-R989` | ARBORA-OPS-R989 | ARBORA-OPS-R989 | n/a: read-only | n/a: read-only | n/a: read-only | n/a: the limit bound is the param model | ARBORA-OPS-R989 | n/a: the value envelope is unchanged |
| `ARBORA-OPS-R989.1` | ARBORA-OPS-R989.1 | ARBORA-OPS-R989.1 | n/a: read-only | n/a: read-only | n/a: read-only | n/a: one record | ARBORA-OPS-R989.1 | n/a: the value envelope is unchanged |
| `ARBORA-OPS-R989.2` | ARBORA-OPS-R989.2 | ARBORA-OPS-R989.2 | ARBORA-OPS-R989.2 | n/a: one state write in the task store | ARBORA-OPS-R989.2 | n/a: one record | ARBORA-OPS-R989.2 | ARBORA-OPS-R989.2 |
| `ARBORA-OPS-R989.3` | n/a: no input | n/a: the registry is in process | n/a: read-only | n/a: read-only | n/a: read-only | n/a: one document | n/a: the document is public | ARBORA-OPS-R989.3 |
| `ARBORA-OPS-R990` | ARBORA-OPS-R990 | ARBORA-OPS-R990 | n/a: read-only | ARBORA-OPS-R990 | n/a: read-only | ARBORA-OPS-R990 | ARBORA-OPS-R990 | n/a: the feed stores nothing |
| `ARBORA-OPS-R990.1` | ARBORA-OPS-R990.1 | ARBORA-OPS-R990.1 | ARBORA-OPS-R990.1 | n/a: one engine KV write | ARBORA-OPS-R990.1 | ARBORA-OPS-R990.1 | ARBORA-OPS-R990.1 | n/a: a new record namespace |
| `ARBORA-OPS-R990.2` | ARBORA-OPS-R990.2 | ARBORA-OPS-R990.1 | ARBORA-OPS-R990.1 | n/a: one engine KV write | ARBORA-OPS-R990.2 | n/a: one record | ARBORA-OPS-R990.2 | n/a: a new record namespace |
| `ARBORA-OPS-R990.3` | n/a: no caller input | ARBORA-OPS-R990.3 | n/a: each send is independent | ARBORA-OPS-R990.3 | ARBORA-OPS-R990.3 | ARBORA-OPS-R990.3 | ARBORA-OPS-R990.3 | n/a: sending is off until configured |
| `ARBORA-OPS-R009.11` | n/a: no-input | n/a: engine-refusal-is-the-input | n/a: read-only | ARBORA-OPS-R009.11 | n/a: refusal-is-terminal | n/a: no-new-limit | ARBORA-OPS-R009.11 | n/a: no-wire-change |
