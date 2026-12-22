# Verification contract

Every assertion is run against an exact commit and reports a pass/fail result. Fixture tests are required for a clean checkout and cloud PR; served release probes require separate evidence before completed acceptance. Do not turn an unavailable external environment into a blocking source hook.

## Positive and negative cases

| Area | Positive case | Negative case and required outcome |
|---|---|---|
| Registry | Every packaged wire-callable engine method has one op or a reviewed exclusion. Digest repeatable across two builds | Missing method, stale exclusion, schema or generated artifact drift fails a local gate |
| Resident MCP | Exactly six verbs and four fleet tools appear at boot with correct schemas. FastMCP 4 protocol clients call them | Missing registration fails startup. Retired granular/harvest tool cannot reappear |
| Discovery | Authorized tool, prompt, resource/template, skill, and connector item appear with correct body/schema and same result set across MCP/HTTP/A2A | Unauthorized, stale, duplicate, malformed, or digest-mismatched item is absent or rejects refresh; no partial catalog |
| Resolver | First example for each op ranks it top three; tenant and policy partition feedback | Cross-tenant reward/cache leak rejected; fuzzy match cannot execute a write |
| Load and lifecycle | Native schema matches child, session isolation, list-change and fallback work. One-hour idle expiration and cap behavior | 65th load without explicit eviction returns `LOAD_CAP_EXCEEDED`. Unknown native name denies. Evicted or expired name cannot call |
| Scopes and policy | Exact `mcp:discover`/`mcp:delegate` plus item scopes allow matching caller. Local principal has explicit scopes | `admin`/`kg:admin` alone, unscoped stdio, missing child scope, PDP denial or outage all deny. Policy off stays scope filtered |
| Revocation | A loaded call passes, then scope/policy revision changes. Next call rechecks and notification is queued | Revoked native forwarder, `fleet.call`, HTTP, and A2A must all deny with the same category. No stale-cache grace |
| Effects | READ executes. WRITE requires appropriate plan/idempotency. Destructive requires confirmation. Admin requires console step-up | Caller-supplied actor/tenant rejected. Service child without domain scope/subject read rejected. Replay key conflict rejected |
| Child identity | Distinct package, transport, and runtime MCP names resolve to verified runtime name | Duplicate runtime names and ambiguous aliases reject candidate; static service token cannot be used as caller token |
| Connector pins | Real `tools/list` schema fingerprint matches certified manifest and pack annotations | Empty placeholder schema, changed schema, or missing effect annotation cannot be certified or silently treated as READ |
| Reload | Candidate validates, publishes one generation atomically, sends ordered deltas, re-ingests changed bodies once | Malformed/duplicate/stale/deleted/digest-mismatch candidate retains last-known-good; in-flight drain timeout bounded; no mixed replica generation |
| Assembly/admission | Real generated model's complete `agents` list survives parsing. Capacity acquired all-or-nothing and released on stop | Dict fakes, partial capacity lease, second re-decision, dropped agent, or leaked lease fail |
| Catalog admission | The reader skips a bare registration. Joined servers serve. Status lists the skipped name | Receipt, revision, pin, content and page faults still abort the read |
| Fleet onboarding | The pass registers, attests and imports each configured server. The CLI reports each server | The pass reports a failing server, a registry outage or a missing credential. Other servers and boot continue |
| Lease renewal | A lease that lapses within six hours renews under a new window key. Self-served leases renew | The pass leaves a fresh lease alone. A refused catalog refresh keeps the prior catalog |
| Feeds | Tenant-bound telemetry/security/CI metadata enters catalog and audit through typed ops | Raw secret values, unsanitized identity/IP, cross-tenant events and live trading without write-back authorization reject |

## Authority parity oracle

Table-drive principal kind (human, delegated human, service), tenant, exact scopes, Eunomia mode and decision, effect class, item kind, and surface. Invoke an op through an MCP verb, resident fleet tool, loaded native forwarder, HTTP, and A2A. For equivalent operations assert the same allow/deny and stable error code, including unknown op, missing scope, principal mismatch, PDP down, confirmation required, step-up required, and child failure. Discovery views for each principal must produce the same authorized identities. Engine error codes are preserved verbatim in the envelope; fleet errors preserve the child code and mark the source.

The oracle must include a loaded tool followed by scope removal, policy revision, item deletion, and server identity change. The next call, even by native name without a new `tools/list`, must refuse. Verify audit fields are the same for native forwarder and `act op=fleet.call`; the audit stores only parameter digest, not secret values.

## Reload and served probe

Provision two local arbora replicas, one synthetic child MCP server, a fixture policy, and a disposable durable event store. Capture the callable reload op ID, prior/candidate/active generation IDs and digests, one shared trace ID, and timestamps. Change one tool schema, prompt body, resource/template body, and skill body. Refresh and prove the two replicas converge on the same complete generation. Each affected item has one ordered ingestion receipt, and sessions receive the matching notifications. Hold one call in flight during swap to prove drain behavior. Repeat with a malformed body, duplicate server identity, stale digest, deleted asset, and policy outage. Record last-known-good, error, and absence of partial publication. Restart one replica and replay receipts to prove durability and idempotency.

CI may run this probe with local containers/processes and synthetic credentials. A deployment-specific probe may additionally validate a real cluster, but its absence does not make unrelated cloud PR hooks fail. Completed acceptance requires the served probe to pass against landed code.

## Quality and contribution gates

- Run repository format/lint/type/unit suites, packaged contract regeneration in `--check` mode, and targeted MCP protocol tests from a clean checkout. Pin tools and fixtures in repository manifests; avoid host-only paths and ambient credentials.
- CCCC: new or changed functions meet the repository's cyclomatic/ABC limits. The target is at most 10; the absolute limit is 15. Split orchestration into small typed steps. KISS limits: at most 35 statements, 8 parameters, 20 locals, depth 5, 8 returns and 1 boolean parameter. A file has at most 900 lines and 40 functions, unless generated declarations need a documented different check. No skip, xfail, noqa, or type-ignore is used to hide a failure.
- jscpd: zero new duplicate pairs over merge base. Dupehound: zero new clones. Reuse the existing catalog reader, multiplexer, notification, and served composition paths rather than copying them.
- Static gates check no unregistered surface, no child transport call outside the fleet gateway, all native forwarders call `invoke`, no default-open unknown tool path, exact scope and service-grant registry, and generated artifact parity. Runtime gate checks policy mode matrix and authority parity.
- Fail a PR only for reproducible source, contract, or fixture failures. Record optional remote dependency or live-environment observations as release evidence, with a provisionable substitute for contributor CI.

## Evidence record template

| Commit | Case/gate | Command or fixture | Result | Environment | Timestamp | Receipt or trace |
|---|---|---|---|---|---|---|

No execution result is recorded in this template.

## ARBORA-FLEET-R030

`tests/fleet/test_fleet_access_contracts.py` uses a fake pack with one `ontology://` entry and a fake parser.
- Onboarding registers one source connection and one mapping per contract.
- Each registered mapping is unapproved, and the catalog serves no mapping for its class.
- A second registration adds no duplicate mapping.
- A missing SDK module skips contracts and raises nothing.
- A domain ontology with triple-quoted literals never reaches the parser. A separate contracts body still registers.
- A contracts body that the parser rejects logs a warning with its URI. Onboarding continues.

## Certified fleet execution acceptance

These integration tests have not been executed. Use the actual served intent operations and REST invoke route.
The plan defines fixtures, authority boundaries, matrix coverage and measured capacity thresholds.

| Requirement | Served proof |
|---|---|
| `ARBORA-FLEET-R034.7` | Typed fixtures reject missing bindings and dependency cycles. |
| `ARBORA-FLEET-R034.8` | A stale dependency or one denied tool prevents all workflow calls. |
| `ARBORA-FLEET-R034.9` | Served agents.run reaches the admission gate before AU execution. |
| `ARBORA-FLEET-R034.10` | Unknown tools, cyclic dependencies and revoked grants produce no new effects. |
| `ARBORA-FLEET-R034.11` | Independent trace reads prove atomic-before-composed ordering and exact tool binding. |
| `ARBORA-FLEET-R034.12` | Observe the configured model request and zero denied backend calls. |
| `ARBORA-FLEET-R024.4` | Typed nested request/result round trips preserve every allocation boundary. |
| `ARBORA-FLEET-R024.5` | Observe at least 200 concurrent instances and independent durable results under the declared budget. |
| `ARBORA-FLEET-R024.6` | The served operation reaches the approved SDK provisioner and returned-result consumer. |
| `ARBORA-FLEET-R024.7` | No denied allocation occurs; partial failures retain actual resource identities for cleanup. |
| `ARBORA-FLEET-R024.8` | Counters reconcile with independent runtime and durable result observations. |
| `ARBORA-FLEET-R024.9` | Mock allocations and smaller extrapolated runs cannot establish capacity. |
| `ARBORA-FLEET-R002.3` | Fixtures parse nested definitions and reject missing versions or unknown required fields; `tests/fleet/test_definitions_from_sdk_pack.py` reads a pack the SDK built. |
| `ARBORA-FLEET-R002.4` | Compatible updates publish atomically; incompatible evolution leaves the prior generation active. |
| `ARBORA-FLEET-R002.5` | Real served catalog probes supply both schema versions and verified producer receipts. |
| `ARBORA-FLEET-R002.6` | Missing or contradictory producer evidence never permits a generation swap. |
| `ARBORA-FLEET-R002.7` | Receipt reads identify exactly which definition each admitted workflow consumed. |
| `ARBORA-FLEET-R002.8` | MCP and REST expose the same complete admitted generation. |
| `ARBORA-FLEET-R027.1` | All phases retain one tenant, run identity and exact skill digest. |
| `ARBORA-FLEET-R027.2` | Independent graph and agent observations agree before a successful completion claim. |
| `ARBORA-FLEET-R027.3` | One served request traverses discovery, distribution, provisioning and ingested skill consumption. |
| `ARBORA-FLEET-R027.4` | Denied discovery returns no protected identity; no unauthorized agent or tool effect occurs. |
| `ARBORA-FLEET-R027.5` | The evidence proves graph identity consumption rather than matching copied skill text. |
| `ARBORA-FLEET-R027.6` | Separate helper tests cannot satisfy integrated acceptance. |
| `ARBORA-FLEET-R019.1` | The served integrated tests cover this consumer dependency. |
| `ARBORA-FLEET-R021.1` | The served integrated tests cover this consumer dependency. |
| `ARBORA-FLEET-R005.3` | The served integrated tests cover this consumer dependency. |

## Original parent acceptance coverage

These cases remain required in addition to the fleet execution extension.
Existing tests are reuse targets, not new evidence for these child IDs. The residual integration tests have not been executed for this change.

| Parent obligation | Child coverage | Existing test seam and required proof |
|---|---|---|
| R019 discover/load/call ordering and disabled filtering. | ARBORA-FLEET-R019.2 | Extend tests/api/test_policy_eunomia.py with served phase coverage and engine effect counters. |
| R019 three deployment defaults and off warning. | ARBORA-FLEET-R019.2 | Reuse test_profile_defaults; assert the deployment doctor warning for disabled policy. |
| R019 enabled denial and unreachable service. | ARBORA-FLEET-R019.2 | Reuse test_enabled_denial_and_unavailable_are_distinct and test_missing_pdp_fails_closed; exercise each served phase. |
| R021 exact scopes with no broad-admin substitute, including stdio. | ARBORA-FLEET-R021.2 | Serve both stdio and network clients; allow exact scopes and refuse each broader substitute. |
| R021 unknown native tool denial and active MCP policy middleware. | ARBORA-FLEET-R021.2 | Extend tests/mcp_server/test_graph_tool_surface.py; assert denied visibility and dispatch with middleware active. |
| R027 configured-server selection and fresh-store register/capture/attest/import. | ARBORA-FLEET-R027.7 | Reuse tests/fleet/test_fleet_onboarding.py config filtering and fresh-store multi-server cases. |
| R027 idempotency, admitted servers, per-server failure, registry outage and missing credential. | ARBORA-FLEET-R027.7 | Reuse the same onboarding test suite and assert healthy-server progress and no duplicate imports. |
| R027 complete CLI pass and non-zero exit on any failure. | ARBORA-FLEET-R027.7 | Reuse test_cli_runs_one_full_pass_and_fails_on_any_server through the actual command. |
| R027 background boot with non-blocking, non-fatal failure. | ARBORA-FLEET-R027.7 | Extend test_a_failing_pass_never_escapes_the_boot_thread with live serving and concurrent MCP requests. |

Record exact revisions and bound test IDs separately for these residual children.
A successful certification, workflow or provisioning test cannot substitute for original policy, scope or onboarding coverage.


## Repository source-effect served acceptance

These proposed tests live in tests/fleet/test_repository_source_effect_served.py. This definition change has not run them.
Each row includes positive and negative assertions; all original R003 and R003.1 through R003.3 acceptance remains required.

| Requirement | Proposed function | Required proof |
|---|---|---|
| ARBORA-FLEET-R003.4 | `test_original_fleet_restart` | Restart and fault each admitted writable profile. Observe original receipts without duplicate effects and no partial protocol state. Missing previews and mismatched keys must prevent writes. |
| ARBORA-FLEET-R003.5 | `test_request_binding` | Round-trip seeded byte fixtures through HTTP and MCP. Compare canonical projections and refuse each independently altered field. |
| ARBORA-FLEET-R003.6 | `test_trusted_composition` | A served request reaches the real admitted connector once. Unbound configuration and direct native bypass attempts reach it zero times. |
| ARBORA-FLEET-R003.7 | `test_commit_binding` | One exact approved preview commits. Each binding change, invalid lease and missing required step-up produces zero provider mutations. |
| ARBORA-FLEET-R003.8 | `test_actual_effect_readback` | Serve preview, approval and commit against a disposable provider. Independently read its revision and durable graph attempt. An echoed flag or unbound receipt must refuse success. |
| ARBORA-FLEET-R003.9 | `test_refusal_parity` | Observe zero denied mutations on both surfaces. Inject readback failure after an effect and observe uncertainty without another write. |
| ARBORA-FLEET-R003.10 | `test_restart_replay` | Race identical calls and crash at each effect boundary. Restart both processes and prove one effect or a truthful unresolved result. |


### Original parent coverage

| Original obligation | Retained coverage |
|---|---|
| Typed, previewed registry operation with no unguarded native child tool | R003.1, R003.2 and R003.4; verify actual served exposure and refused bypass |
| Preview/key matching and identical replayed receipt | R003.2 and R003.4; include generic writable profiles, not only repository files |
| Writable-fleet correctness across service restart and fault | R003.3 and R003.4; restart each admitted profile and observe durable results |

The original restart/fault acceptance includes absence of partial protocol state. Record uncertainty completely when an external effect is possible.
An uncertain result is not evidence that a provider write rolled back. Preserve original assertions; repository-only coverage is insufficient.

### Real served fixture and sequence

Start the actual Arbora serving composition, a durable graph service and an admitted SDK connector in separate processes.
Use a contributor-owned disposable provider repository and trusted fixture configuration; credentials stay outside recorded evidence.
Record exact commits, registered operations, schema/configuration digests, authority fixtures and invocation surfaces.
Imported classes, direct helper calls and in-memory receipt fakes cannot satisfy this served acceptance.
Missing producer exports, connector composition or qualified replay binding must produce unavailable outcomes, not synthetic success.

1. Form P from the canonical generated change set, full SDK intent and trusted connector-binding digest.
2. Call fleet.write_back.preview through HTTP and MCP. Observe SDK dry_run and exact digest-bound preview with zero provider mutations.
3. Prepare fleet.write_back.commit using identical P and the SDK key. Observe its existing commit-operation confirmation binding without mutation.
4. Record explicit approval of the canonical change set through existing authority and complete required confirmation/step-up.
   If approval changes the canonical request, repeat preview and preparation; no changed P can reuse the old binding.
5. Call commit with identical P, the commit plan and original SDK key. Observe the admitted SDK call and one conditional provider effect.
6. Independently read the returned immutable provider revision and path. Compare exact bytes, size and executable mode with approved intent.
7. Read the durable graph attempt through a separate client. Match its request, revision and observation digest with the SDK receipt.
8. Repeat and race identical requests. Restart both host and connector; recover the identical proven receipt with no additional effect.

Use SDK's exact byte vectors, including empty bytes, non-ASCII UTF-8, distinct CRLF/LF and embedded zero bytes.
Generate the 4096-byte vector with `payload[index] = (73*index + 19) mod 256`, index=0..4095.
Across processes and both surfaces, identical P must yield identical params_digest and SDK change-set/patch digests.
An identical durable replay must preserve the SDK receipt digest. Different actual effect revisions must not be hidden by digest equality.

### Negative and recovery matrix

Independently change connector, source instance, repository, target, path, immutable base, payload bytes/digest/size, executable mode and adapter digest.
Also change actor, tenant, approval, effect key, trusted binding, policy and registry revision.
Test unknown fields, sole-field patch/scope/provenance violations, missing approval/audit, expired requests and outer/inner key mismatches.
Use traversal, symlink and encoded path aliases, denied scopes, policy outage, wrong principal and failed subject-read checks.
Test missing step-up, expired plans and a preview-operation lease submitted to commit. Each pre-effect refusal causes zero provider mutations.
Race a provider base change after preflight. The SDK must reject at effect time without overwriting the competing revision.
A denied direct native child call must not reach the write-back producer. Read-only hydration never supplies approval.

Inject a failed or mismatched independent readback after a possible effect. Assert an indeterminate outcome and zero additional mutations.
Reject a response containing only an echoed key, applied flag, mutable revision or mismatched receipt identity/digest.
Preserve engine/fleet error provenance through the existing error envelope; HTTP and MCP must agree on refusal category and effect count.

Crash before plan consumption, after consumption before SDK dispatch, after provider effect, after readback and after durable receipt before response.
Restart both processes against the same authorities. Require a proven original effect, authoritative no-effect, or a truthful unresolved result.
After authoritative no-effect, only a still-authorized conditional retry may proceed; a changed base requires new approval.
A consumed lease, a missing receipt, or another writer's identical bytes must never trigger blind reapply.
Audit and receipt failures after mutation preserve uncertainty and known references rather than claiming rollback.
Record request, plan, audit and SDK receipt associations with actual provider-call counters and fresh durable reads.


## OpenAPI operation schema preflight (`ARBORA-FLEET-R035`)

Run `uv run --no-sync pytest tests/fleet/test_multiplexer_schema_disclosure.py` against the frozen Arbora lock and merged public SDK source. The fixture cases prove ordered reconstruction and compare both selected schemas before invocation. Stale manifests, missing fragments, absent output schema and mismatched action must refuse before the operation call. Changed catalog, denied session, OAuth-session mismatch and uncertain-write replay must also refuse before that call. These tests use fake child sessions and do not prove live provider publication, production credentials, deployment, or provider effects. Report focused consumer evidence separately from any later live/release evidence.

Cover non-prefixed OAuth aliases with stale disclosures and ordinary tools without schema metadata. Release preflight before cancelling its caller to prove the final-send cancellation fence. Cancel and refuse a half-open preflight, then prove a later healthy probe succeeds without replay. Compare CI's EG source revision with the lock and inspect the pinned SDK's public disclosure exports.

## Additional owner requirements

- `ARBORA-FLEET-R024.10`: Future tests cover acceptance and refusals in requirements.md. Tests have not run.
- `ARBORA-FLEET-R024.11`: Future tests cover acceptance and refusals in requirements.md. Tests have not run.
- `ARBORA-FLEET-R002.9`: Future tests cover acceptance and refusals in requirements.md. Tests have not run.
- `ARBORA-FLEET-R034.13`: Future tests cover acceptance and refusals in requirements.md. Tests have not run.
- `ARBORA-FLEET-R034.14`: Future tests cover acceptance and refusals in requirements.md. Tests have not run.

## ARBORA-FLEET-R036 acceptance

| Case | Row | Proving test and observation |
|---|---|---|

| Model | `ARBORA-FLEET-R036.1` | `tests/fleet/test_connect_contract.py::test_contract_record_round_trips`: A round trip keeps every field and refuses a blank connector. |

| Behavior | `ARBORA-FLEET-R036.2` | `tests/fleet/test_connect_contract.py::test_only_changed_resources_import`: A second connect with one changed resource sends one import. |

| Wiring | `ARBORA-FLEET-R036.3` | `tests/fleet/test_connect_contract.py::test_list_changed_reaches_onboard`: A served connect and a `list_changed` event both reach `onboard`. |

| Refusal | `ARBORA-FLEET-R036.4` | `tests/fleet/test_connect_contract.py::test_contract_refusals`: Each case records its reason, and a rejected connector serves no tools. |

| Evidence | `ARBORA-FLEET-R036.5` | `tests/fleet/test_connect_contract.py::test_status_reports_contract`: The status read shows the digests and the engine receipts. |

| Hot-path proof | `ARBORA-FLEET-R036.6` | `tests/fleet/test_connect_contract_served.py::test_first_connect_and_list_changed_reimport_only_changed`: The first connect imports all resources, and the change imports only the seed graph. |


Hot-path proof for `ARBORA-FLEET-R036`: `tests/fleet/test_connect_contract_served.py::test_first_connect_and_list_changed_reimport_only_changed`.

## ARBORA-FLEET-R037 acceptance

| Case | Row | Proving test and observation |
|---|---|---|

| Model | `ARBORA-FLEET-R037.1` | `tests/fleet/test_job_loads.py::test_job_load_round_trips`: A round trip keeps every field and refuses an empty request. |

| Behavior | `ARBORA-FLEET-R037.2` | `tests/fleet/test_job_loads.py::test_loads_only_answered_tools`: A 300-tool fleet loads only the answered tools. |

| Wiring | `ARBORA-FLEET-R037.3` | `tests/fleet/test_job_loads.py::test_find_job_reaches_load_tools`: A served `find` with a job reaches `load_tools`. |

| Refusal | `ARBORA-FLEET-R037.4` | `tests/fleet/test_job_loads.py::test_job_load_refusals`: Each case loads no tool and returns its reason. |

| Evidence | `ARBORA-FLEET-R037.5` | `tests/fleet/test_job_loads.py::test_result_cites_decision`: Each loaded tool names its decision premise. |

| Hot-path proof | `ARBORA-FLEET-R037.6` | `tests/fleet/test_job_loads_served.py::test_find_job_lazily_loads_answered_tools`: The session lists only the answered search tools, and `tools/list_changed` fires once. |


Hot-path proof for `ARBORA-FLEET-R037`: `tests/fleet/test_job_loads_served.py::test_find_job_lazily_loads_answered_tools`.

## ARBORA-FLEET-R038 acceptance

| Case | Row | Proving test and observation |
|---|---|---|
| Evidence | `ARBORA-FLEET-R038` | `tests/fleet/test_protocol_roles.py::test_one_implementation_per_role`: An import-graph test fails when a arbora module implements a connector transport or connector server scaffolding. |

## ARBORA-FLEET-R029.1 acceptance

| Case | Row | Proving test and observation |
|---|---|---|
| Refusal | `ARBORA-FLEET-R029.1` | `tests/api/test_fleet_effect.py::test_unscoped_search_without_query_is_invalid_argument`: an empty unscoped search raises `INVALID_ARGUMENT` with `field: query`, mapped to HTTP 400, and the gateway never runs. |
| Admission | `ARBORA-FLEET-R029.1` | `tests/api/test_fleet_effect.py::test_query_browse_or_server_scope_reaches_the_gateway`: a query, `browse: true` or a `servers` filter reaches the gateway. |

## ARBORA-FLEET-R029.2 acceptance

| Case | Row | Proving test and observation |
|---|---|---|
| Boundary | `ARBORA-FLEET-R029.2` | `tests/mcp_server/test_agent_control.py::test_the_rlm_operation_is_served_outside_the_tool_table`: `rlm.run` is offered, and the tool table has no such entry. |

## ARBORA-FLEET-R015.1 acceptance

| Case | Row | Proving test and observation |
|---|---|---|
| Child refusal | `ARBORA-FLEET-R015.1` | `tests/fleet/test_child_failure_classification.py::test_child_refusal_inside_task_group_keeps_child_message`: a child JSON-RPC error inside a task group answers `CHILD_REFUSED` with the child's message. The log names the server and cause. |
| Transport | `ARBORA-FLEET-R015.1` | `tests/fleet/test_child_failure_classification.py::test_transport_leaf_is_unavailable_not_refused` and `::test_dead_session_signature_is_unavailable`: a transport leaf or a stopped session answers `UNAVAILABLE`. |
| Redaction | `ARBORA-FLEET-R015.1` | `tests/fleet/test_child_failure_classification.py::test_credential_text_is_redacted_from_log_and_result`: a credential in the child's text reaches neither the log nor the result. |
| Unmountable child | `ARBORA-FLEET-R015.1` | `tests/fleet/test_child_failure_classification.py::test_unmountable_child_answers_unavailable_without_dispatch`: a child absent from the catalog answers `UNAVAILABLE`. |
| Pipeline unwrap | `ARBORA-FLEET-R015.1` | `tests/fleet/test_child_failure_classification.py::test_pipeline_unwraps_a_single_grouped_refusal` and `::test_pipeline_keeps_unsettled_for_an_unknown_grouped_cause`. |
| Nested object arguments | `ARBORA-FLEET-R015.1` | `tests/fleet/test_child_failure_classification.py::test_governed_call_hands_children_plain_json_for_nested_objects`: a frozen nested object and array argument reaches the child as plain `dict` and `list`; `::test_delegated_bound_check_rejects_frozen_mapping` pins why the thaw is needed. |
| Unsettled outcome | `ARBORA-FLEET-R015.1` | `tests/fleet/test_child_failure_classification.py::test_indeterminate_message_states_unknown_outcome` and `::test_unacquired_reservation_and_timeout_log_their_cause`: `INDETERMINATE` says the outcome is unknown, and the pipeline logs the unsettled cause. |
| Remote tracing child | `ARBORA-FLEET-R015.1` | `tests/fleet/test_multiplexer_dynamic_gateway.py::test_load_catalog_admits_remote_langfuse_entry_without_projection`: the catalog keeps a remote tracing-service child unchanged, with or without keys. |

- `ARBORA-FLEET-R041`: See each child.
- `ARBORA-FLEET-R041.1`: `tests/fleet/test_auto_onboard.py::test_trigger_and_counts_round_trip` stores and reads a record.
- `ARBORA-FLEET-R041.2`: `tests/fleet/test_auto_onboard.py::test_registration_and_release_start_one_pass_each` registers a fixture, then bumps its manifest digest.
- `ARBORA-FLEET-R041.3`: `tests/fleet/test_auto_onboard.py::test_every_trigger_reaches_the_one_onboard_function` patches `onboard` and drives each trigger.
- `ARBORA-FLEET-R041.4`: `tests/fleet/test_auto_onboard.py::test_orphan_refusal_marks_contract_rejected_and_admits_no_tools`.
- `ARBORA-FLEET-R041.5`: `tests/fleet/test_auto_onboard.py::test_status_reports_counts_digests_receipt_and_reason`.
- `ARBORA-FLEET-R041.6`: `tests/fleet/test_auto_onboard_served.py::test_register_then_release_serves_all_surfaces_without_manual_step`.
- `ARBORA-FLEET-R041.7`: `tests/fleet/test_handshake_onboard.py::test_completed_handshake_starts_one_pass_and_imports_full_pack` connects a fixture connector and calls nothing else.
- `ARBORA-FLEET-R041.8`: `tests/fleet/test_handshake_onboard.py::test_reconnect_recaptures_only_on_version_or_digest_change` reconnects unchanged, then with a new digest.
- `ARBORA-FLEET-R041.9`: `tests/fleet/test_handshake_onboard.py::test_failed_capture_serves_tools_reports_gap_and_retries_with_backoff`.
- `ARBORA-FLEET-R041.10`: `tests/fleet/test_handshake_onboard.py::test_large_shrink_on_handshake_waits_for_mass_withdrawal_approval`.
- `ARBORA-FLEET-R015.2`: `tests/fleet/test_plan_confirmation.py` (real SDK-guarded child: confirmed delete runs; unconfirmed and other-tool plans are cancelled; expired, mismatched and unknown plans dispatch nothing).
- `ARBORA-FLEET-R015.3`: `tests/test_data_migrations.py::test_spent_budget_and_unreadable_ledger_are_distinct_denials` (doubles) and `::test_native_unreadable_ledger_denial_names_the_cause` (released native engine).
- `ARBORA-FLEET-R015.5`: `tests/access/test_policy_refusal_causes.py::test_three_refusal_causes_have_distinct_text` (doubles; spent budget, unreadable ledger and failed audit write give three distinct refusals, and the audit-write warning names class, kind and target without params).
- `ARBORA-FLEET-R015.6`: `tests/fleet/test_plan_confirmation.py::test_a_declared_destructive_tool_needs_a_plan_whatever_its_arguments_say` and `tests/fleet/test_plan_confirmation.py::test_the_declared_destructive_hint_alone_classifies_the_call` (L3: a destructive `fleet.call` with `confirm: true` and no plan dispatches nothing; the annotation alone classifies the call).
- `ARBORA-FLEET-R015.7`: `tests/access/test_builtin_pack_budget.py::test_fresh_deploy_leaves_the_full_budget_for_connectors` and `::test_connector_imports_beyond_the_cap_are_still_held` (doubles; the shipped default policy, three built-in imports, then three admitted connector imports with no hold and a fourth held at the cap).
- `ARBORA-FLEET-R015.8`: `tests/access/test_shipped_publications.py` (the library and a task-plan schema at their shipped digest run unattended under the shipped default policy; another digest, another target and a missing digest are held; an operator rule overrides the built-in run), `tests/access/test_shipped_publication_budget.py` (every schema the installed engine exports publishes under an operator rule that names only the task-plan component, spending none of the rule's inherited rate or blast-radius budget) and `tests/mcp_server/test_task_plan_receipts.py::test_an_authored_schema_action_stays_held_under_the_default_policy` (doubles at the engine boundary only).
- `ARBORA-FLEET-R015.4`: `tests/fleet/test_source_executor.py::test_connector_row_request_maps_budget_and_pushed_filter`, `::test_arguments_outside_the_tool_schema_are_refused_before_any_call` and `::test_executor_codes_map_to_the_seam_codes_and_name_the_missing_source`, each at the executor boundary.
- `ARBORA-FLEET-R041.15`: `tests/fleet/test_declarations.py::test_sdk_pack_declaration_is_read_from_its_archive_section`, `::test_a_section_that_does_not_match_its_digest_is_refused`, `::test_sdk_pack_ontology_bodies_are_read_from_the_archive`.
- `ARBORA-FLEET-R041.16`: `tests/api/test_served_replay_owners.py::test_served_pack_status_is_a_read_and_reaches_dispatch_without_a_key`, `::test_pack_status_tenant_comes_from_the_caller_not_the_request`.
- `ARBORA-FLEET-R041.17`: `tests/fleet/test_catalog_graph.py::test_pack_becomes_typed_assets_candidates_and_lineage`, `tests/fleet/test_catalog_graph.py::test_ntriples_escape_literals_and_dedupe`, `tests/fleet/test_catalog_graph.py::test_a_refused_catalog_write_fails_the_connector_with_its_code`.
- `ARBORA-FLEET-R041.18`: `tests/fleet/test_handshake_onboard.py::test_handshake_pass_scopes_its_loop_transports`.
- `ARBORA-FLEET-R042`: See each child.
- `ARBORA-FLEET-R042.1`: `tests/fleet/test_source_approval.py::test_decision_round_trips`.
- `ARBORA-FLEET-R042.2`: `tests/fleet/test_source_approval.py::test_read_only_admitted_contract_is_approved_and_write_contract_is_held`.
- `ARBORA-FLEET-R042.3`: `tests/fleet/test_source_approval.py::test_onboard_calls_policy_and_engine_registry_once`.
- `ARBORA-FLEET-R042.4`: `tests/fleet/test_source_approval.py::test_secret_unknown_kind_write_and_outage_hold_the_mapping`.
- `ARBORA-FLEET-R042.5`: `tests/fleet/test_source_approval.py::test_catalog_reports_approved_and_held_counts_with_reason`.
- `ARBORA-FLEET-R042.6`: `tests/fleet/test_source_approval_served.py::test_onboarded_read_contract_serves_rows_and_held_contract_serves_none`.
- `ARBORA-FLEET-R043`: See each child.
- `ARBORA-FLEET-R043.1`: `tests/api/test_query_federation.py::test_view_names_connector_contract_and_mapping`.
- `ARBORA-FLEET-R043.2`: `tests/api/test_query_federation.py::test_query_reports_virtual_sources_and_sources_op_lists_granted_ones`.
- `ARBORA-FLEET-R043.3`: `tests/api/test_query_federation.py::test_rest_and_mcp_project_the_same_sources_operation`.
- `ARBORA-FLEET-R043.4`: `tests/api/test_query_federation.py::test_ungranted_held_and_over_budget_sources_refuse_with_typed_codes`.
- `ARBORA-FLEET-R043.5`: `tests/api/test_query_federation.py::test_audit_line_names_sources_and_holds_no_rows`.
- `ARBORA-FLEET-R043.6`: `tests/api/test_query_federation_served.py::test_nl_question_spans_native_facts_and_live_connector_rows`.
- `ARBORA-FLEET-R043.7`: `tests/fleet/test_source_executor.py::test_reads_page_through_fleet_call_with_caller_delegation_and_per_source_errors`.
- `ARBORA-FLEET-R044.1`: `tests/test_installed_content.py`.
- `ARBORA-FLEET-R044.2`: `tests/test_installed_content.py`.
- `ARBORA-FLEET-R044.3`: `tests/test_installed_content.py`.
- `ARBORA-FLEET-R044.4`: `tests/test_installed_content.py`.
- `ARBORA-FLEET-R044.5`: `tests/test_installed_content.py`.

### R015/R029 WebUI bridge integration evidence

The WebUI bridge is configured by the host and discovered through the existing preloaded `find` tool. Browser API support and active per-session registrations are separate facts. No preload grants identity, attended consent, execution permission or a browser session. Boot, discovery, owner isolation and teardown regression checks are required; full web-agent execution acceptance remains open.

Discovery retirement regression: controlled verification interleavings cover disconnect and same-reference channel replacement. The final locked snapshot excludes retired or replaced candidates without changing caller authority. Full composed frontend/backend and delegated web-agent execution acceptance remain open.

Served intent integration regression: native harness and WebUI inventories include the served intent registry as well as backing tools. Real FastMCP calls preserve two synthetic owner/tenant sessions and refuse unregistered host tools. This proves the preload inventory path, not attended agent execution.

Live proposal tests cover missing origins, exact acceptance, mutation confirmation, replay refusal and disconnect. Controlled cancellations cover lease issuance, cleanup and same-process origin closure. Payload and provenance validation reject invalid data. Full acceptance remains open for authenticated session continuity and distributed cancellation. Cancellation before origin registration or in another worker does not yet revoke the local origin. The shared browser consumer and served agent path require separate composed acceptance.

Served effect ownership: `tests/fleet/test_attended_proposal_effect_owner.py` exercises the production `EgEffectJournal` over synthetic WorkItem and audit ports. Concurrent requests and same-run completed replay emit no duplicate proposal or execution. Cancellation leaves retry indeterminate without redispatch. Missing, foreign-run, foreign-session and retired origins cannot recover cached browser results. Checks include retirement during journal or audit reads. `tests/test_a2a_extension_lifespan.py` covers SDK scope ownership under real FastMCP. It tests startup, background and teardown failures, plus joined cancellation cleanup. The composed default AgentRunExecutor and multiplexer with synthetic identities reach read acceptance and separate mutation confirmation. Authenticated rendered-browser acceptance remains open. Synthetic ports and browser responders do not prove login, attended receipt or WebSocket session continuity.

Reproduce the composed journey with `uv run --no-sync pytest tests/fleet/test_attended_proposal_agent_journey.py`. This test owns real startup and shutdown, with synthetic model, engine and browser ports. It checks consent, separate mutation confirmation, completed replay, cancellation and cross-run refusal.

`tests/webui_host/attended_admission.md` documents the independent admission probe and required auth-owner interfaces. The probe records middleware behavior; it does not prove login or rendered-browser execution.

## Native served node-label readback (R015)

`tests/test_served_engine_native_labels.py` uses the actual ServedEngine pool and
an explicitly selected matching released server in an isolated anonymous store.
It covers create/add read-by-label and canonical ActionPolicy ledger readback.
Legacy type-only records stay unchanged and do not become labeled receipts.
An absent native binary skips explicitly; these tests do not qualify browser admission.

## Caller-bound served browser state (R015)

`tests/browser_control/test_served_browser_authority.py` exercises the actual
ServedEngine and WebUI factory contract. Native cases use the explicitly selected
released server and isolated anonymous store from the node-label fixture.
They cover node create/read/CAS, typed atomic trace edges, caller scope and graph mismatch.
They also cover absent ambient authority and revocation across the client-pool await.
Factory installation grants no channel, attended proof or operation authority.

### R015 terminal channel-retirement authority loss

`tests/browser_control/test_browser_control_service.py::test_disconnect_reports_terminal_retirement_authority_loss`
verifies expired, missing, and scope-lost authority stop cleanup with an error.
The local channel is absent; durable registration remains unresolved.
The existing transient-retirement regression still requires a successful retry.

## Unqualified historical policy accounting (R015)

`tests/access/test_legacy_policy_history.py` reproduces type-only audit history
against the released native server. Such candidates make requested-kind accounting
unavailable. Existing rate and blast checks then refuse unused-budget assumptions.
The test verifies that the old record remains unchanged and unrelated kinds still work.
This is safe refusal, not historical migration or receipt qualification.

## Production CLI diagnostic streams

ARBORA-FLEET-R027.9: test_cli_retains_diagnostics_on_stderr_and_one_json_report covers successful, partial and exceptional results. It checks retained stderr diagnostics, exact JSON decoding and stdout restoration. The ordered test imports the served-browser factory before provisioning and onboarding. It retains their original JSON assertions against released WebUI2.8.2. This is process-composition evidence, not a package release or live fleet acceptance.

ARBORA-FLEET-R027.10: test_a_receipt_past_the_age_bound_is_renewed_by_an_attest restarts past the receipt age bound with an injected clock and checks one attest naming the stale receipt; a fresh receipt attests nothing and an absent one attests. `tests/test_real_boot_receipt_restart.py::test_a_restart_past_the_receipt_age_bound_still_serves_the_catalog` (heavy engine) restarts arbora on a real engine past a short bound and waits for the catalog to converge.

ARBORA-FLEET-R027 retains the planned qualification of the complete original onboarding matrix through installed providers. The stream tests do not discharge registration, capture, attestation, import or boot acceptance.

## Medulla companion rows (2026-10-28)

- `ARBORA-FLEET-R052`: Future tests cover the acceptance and refusals in requirements.md. Tests have not run.
- `ARBORA-FLEET-R052.1`: Future tests cover the acceptance and refusals in requirements.md. Tests have not run.
- `ARBORA-FLEET-R052.2`: Future tests cover the acceptance and refusals in requirements.md. Tests have not run.
- `ARBORA-FLEET-R052.3`: Future tests cover the acceptance and refusals in requirements.md. Tests have not run.
- `ARBORA-FLEET-R052.4`: Future tests cover the acceptance and refusals in requirements.md. Tests have not run.
- `ARBORA-FLEET-R052.4.1`: Future tests cover the acceptance and refusals in requirements.md. Tests have not run.
- `ARBORA-FLEET-R052.4.2`: Future tests cover the acceptance and refusals in requirements.md. Tests have not run.
- `ARBORA-FLEET-R052.4.3`: Future tests cover the acceptance and refusals in requirements.md. Tests have not run.
- `ARBORA-FLEET-R052.4.4`: Future tests cover the acceptance and refusals in requirements.md. Tests have not run.
- `ARBORA-FLEET-R052.4.5`: Future tests cover the acceptance and refusals in requirements.md. Tests have not run.
- `ARBORA-FLEET-R052.4.6`: Future tests cover the acceptance and refusals in requirements.md. Tests have not run.
- `ARBORA-FLEET-R052.6`: Future tests cover the acceptance and refusals in requirements.md. Tests have not run.
- `ARBORA-FLEET-R053`: Future tests cover the acceptance and refusals in requirements.md. Tests have not run.
- `ARBORA-FLEET-R045`: Future tests cover the acceptance and refusals in requirements.md. Tests have not run.
- `ARBORA-FLEET-R034.15`: Future tests cover the acceptance and refusals in requirements.md. Tests have not run.

## Entries added for rows without a prior entry

| Test ID | Requirement | Expected observation |
|---|---|---|
| T-ARBORA-FLEET-R041.19 | ARBORA-FLEET-R041.19 | Test: `tests/fleet/test_auto_onboard.py::test_commit_then_projection_failure_names_code_and_graph_and_reprojects_once`. |
| T-ARBORA-FLEET-R041.20 | ARBORA-FLEET-R041.20 | Test: `tests/fleet/test_auto_onboard.py::test_pass_longer_than_authority_lifetime_renews_between_imports`. |
| T-ARBORA-FLEET-R041.20.1 | ARBORA-FLEET-R041.20.1 | Tests: `tests/security/test_process_authority.py::test_lease_authority_renews_a_near_expiry_lease_once`, `tests/fleet/test_auto_onboard.py::test_onboard_fleet_wires_the_session_lease_as_the_renew_authority`, `tests/fleet/test_fleet_onboarding.py::test_service_wires_the_authority_renew_hook_into_the_pass`. |
| T-ARBORA-FLEET-R041.21 | ARBORA-FLEET-R041.21 | Test: `tests/fleet/test_catalog_attest.py::test_attest_key_changes_when_the_published_component_moves`. |

## Entries added for rows without a prior entry

| Test ID | Requirement | Expected observation |
|---|---|---|
| T-ARBORA-FLEET-R003.2 | ARBORA-FLEET-R003.2 | Test: `tests/api/test_write_back_ops.py::test_preview_commit_replay_and_refusals` (L2) covers preview-then-commit, replayed commit returning the original receipt, no preview and a mismatched key. |
| T-ARBORA-FLEET-R008.2 | ARBORA-FLEET-R008.2 | Test: `tests/fleet/test_feed_catalog_served.py::test_feed_events_sanitized_and_tenant_scoped` (L3) feeds one event per kind and a rejected one through `find` over HTTP and MCP. |
| T-ARBORA-FLEET-R009.2 | ARBORA-FLEET-R009.2 | Test: `tests/a2a/test_run_admission_capacity_served.py::test_evaluate_commit_publish_with_capacity` (L3) drives grant, one re-decision, publish and release on stop. |
| T-ARBORA-FLEET-R003.3 | ARBORA-FLEET-R003.3 | Test: `tests/fleet/test_write_back_restart.py::test_write_back_survives_restart` (L3) rebuilds the registry mid-sequence and asserts one effect and an unchanged receipt. |
| T-ARBORA-FLEET-R006.3.2 | ARBORA-FLEET-R006.3.2 | The inventory test confirms `_harvest_resource_bodies` no longer exists and the skill/prompt discovery tests still pass. |
| T-ARBORA-FLEET-R006.3.3 | ARBORA-FLEET-R006.3.3 | Test: `tests/fleet/test_harvest_inventory.py::test_deadline_helpers_absent` (L1) asserts the symbols are gone; the probe deadline tests still pass. |
| T-ARBORA-FLEET-R006.3.4 | ARBORA-FLEET-R006.3.4 | Test: `tests/fleet/test_harvest_inventory.py::test_harvest_specs_absent` (L1) asserts the spec symbols are gone; the `_probe_skills` and `_probe_prompts` tests pass. |
| T-ARBORA-FLEET-R006.4 | ARBORA-FLEET-R006.4 | Test: `tests/fleet/test_harvest_inventory.py::test_no_harvest_named_symbol` (L1) greps `multiplexer.py` for `_harvest` names outside comments; `probe_catalog` tests pass. |
| T-ARBORA-FLEET-R006.5 | ARBORA-FLEET-R006.5 | Test: `tests/fleet/test_no_harvest_remains.py::test_baseline_is_zero` (L1) passes. |
| T-ARBORA-FLEET-R007.1 | ARBORA-FLEET-R007.1 | Retired; owned by scion-sdk. |
| T-ARBORA-FLEET-R007.2 | ARBORA-FLEET-R007.2 | Test: `tests/mcp_server/test_arbora_surface_native_primitives.py::test_backing_surface_exposes_prompts_resources_and_templates` lists the prompt, the resource and the template and reads both through an MCP client. |
| T-ARBORA-FLEET-R007.3 | ARBORA-FLEET-R007.3 | Test: `tests/mcp/test_fastmcp4_native.py::test_served_bridge_native_primitives` (L3) runs against the started MCP surface. |
| T-ARBORA-FLEET-R012.1 | ARBORA-FLEET-R012.1 | A test builds the registry from an in-memory method catalog, proves a malformed catalog refuses the build and a catalog digest change moves the registry digest. A source scan finds no read of the packaged contract directory. |
| T-ARBORA-FLEET-R012.2 | ARBORA-FLEET-R012.2 | Test: `tests/api/test_pending_engine_scopes.py::test_an_operation_with_a_listed_scope_is_not_offered` (L3) and `tests/api/test_pending_engine_scopes.py::test_no_listed_scope_is_in_the_pinned_catalog` (L1). |
| T-ARBORA-FLEET-R022 | ARBORA-FLEET-R022 | Test: `tests/fleet/test_catalog_replay.py::test_replay_twice_same_state` (L3) replays a delta sequence twice through the booted catalog. It asserts identical state, the gap refusal and the digest refusal. |
| T-ARBORA-FLEET-R024.2 | ARBORA-FLEET-R024.2 | Test: `tests/fleet/test_fleet_ops_served.py::test_reconcile_scale_and_watch_served` (L3) reproduces the recorded scale-up, scale-down and watch decisions and refuses an unauthorized caller. |
| T-ARBORA-FLEET-R033.1 | ARBORA-FLEET-R033.1 | Test: `tests/gateway/test_servers_reader.py::test_servers_scoped_by_tenant_and_principal` (L3) lists only servers visible to the calling tenant and principal through the served route. |
| T-ARBORA-FLEET-R033.2 | ARBORA-FLEET-R033.2 | Test: `tests/gateway/test_servers_reader.py::test_refusals_leak_no_records` (L3) asserts each code and an empty body. |
| T-ARBORA-FLEET-R034.1 | ARBORA-FLEET-R034.1 | Test: `tests/fleet/test_admission_models.py::test_required_fields` (L1) refuses each missing field. |
| T-ARBORA-FLEET-R034.2 | ARBORA-FLEET-R034.2 | Test: `tests/fleet/test_admission_models.py::test_default_policies_pass_and_fail` (L2) covers pass, over-limit and each missing workflow field. |
| T-ARBORA-FLEET-R034.3 | ARBORA-FLEET-R034.3 | Test: `tests/fleet/test_admission_wiring.py::test_policies_run_before_effect` (L3) asserts the order through the served route. |
| T-ARBORA-FLEET-R034.4 | ARBORA-FLEET-R034.4 | Test: `tests/fleet/test_admission_wiring.py::test_refusal_names_field_or_limit` (L3) asserts both codes and their detail. |
| T-ARBORA-FLEET-R034.5 | ARBORA-FLEET-R034.5 | Test: `tests/fleet/test_admission_wiring.py::test_trace_records_digest_policy_fields` (L3) reads the trace back. |
| T-ARBORA-FLEET-R034.6 | ARBORA-FLEET-R034.6 | Test: `tests/fleet/test_admission_hot_path.py::test_unsafe_ownerless_and_complete` (L3) passes over HTTP and MCP. |
| T-ARBORA-FLEET-R039.1 | ARBORA-FLEET-R039.1 | Test: `tests/api/test_domain_pack_contract.py::test_request_and_result_fields` (L1). It lists both models and fails on an extra field. |
| T-ARBORA-FLEET-R039.2 | ARBORA-FLEET-R039.2 | Test: `tests/api/test_domain_pack_contract.py::test_result_equals_three_engine_responses` (L2). A recorded-engine fixture compares the result with the three responses. |
| T-ARBORA-FLEET-R039.3 | ARBORA-FLEET-R039.3 | Test: `tests/api/test_domain_pack_contract.py::test_served_tool_reaches_three_engine_methods` (L3). It asserts the three recorded engine calls under the caller tenant. |
| T-ARBORA-FLEET-R039.4 | ARBORA-FLEET-R039.4 | Test: `tests/api/test_domain_pack_contract.py::test_refusals_carry_stable_codes` (L3). One case per refusal asserts the stable code. |
| T-ARBORA-FLEET-R039.5 | ARBORA-FLEET-R039.5 | Test: `tests/api/test_domain_pack_contract.py::test_result_carries_digest_and_request_ids` (L3). |
| T-ARBORA-FLEET-R039.6 | ARBORA-FLEET-R039.6 | Test: `tests/fleet/test_domain_pack_served.py::test_domain_pack_read_composes_engine_methods` (L4). |
| T-ARBORA-FLEET-R041.17.1 | ARBORA-FLEET-R041.17.1 | `tests/fleet/test_catalog_graph.py::test_onboarding_writes_owner_version_hops_and_schema_nodes` (L3, served onboarding against a loopback engine). |
| T-ARBORA-FLEET-R051.2.1 | ARBORA-FLEET-R051.2.1 | Test: `tests/fleet/test_catalog_convergence_served.py::test_convergence_read_over_mcp` (L4) reads the state over MCP. |
| T-ARBORA-FLEET-R052.5 | ARBORA-FLEET-R052.5 | Test: `tests/fleet/test_cq_xsrc_served.py::test_three_questions_over_http_and_mcp` (L3) runs each question over HTTP and MCP against a loopback engine. |
| T-ARBORA-FLEET-R054 | ARBORA-FLEET-R054 | Test: `tests/fleet/test_connect_contract.py::test_seed_parts_reach_pack_import_on_the_main_shape` (L3) asserts the pack with its `seed_part` entries reaches the engine whole, the receipt's seed digest is read back and each `SEED_*` refusal propagates. |
| T-ARBORA-FLEET-R055 | ARBORA-FLEET-R055 | Test: `tests/fleet/test_orchestration_probes.py::test_execution_answer_through_intent_surface` (L5) asserts seven parts with provenance over a loopback medulla engine. |
| T-ARBORA-FLEET-R056 | ARBORA-FLEET-R056 | Test: `tests/fleet/test_job_downtime_plan_intent.py::test_five_questions_through_intent_surface` (L5) connects two fixture connectors and asks all five questions through `find`. |
| T-ARBORA-FLEET-R057 | ARBORA-FLEET-R057 | Test: `tests/fleet/test_source_executor_access_check.py::test_timeout_denies_every_record` runs the executor against a loopback connector (served). |
| T-ARBORA-FLEET-R058 | ARBORA-FLEET-R058 | Test: `tests/fleet/test_data_prep_bootstrap.py::test_bootstrap_declares_each_capability_once` (L3) uses a recorded engine and asserts one call per capability. |

## Planned tests

Each test below is named by its requirement row, has no running implementation yet, and is written with the row. No pass is inferred.

| Test | Requirements | Level and fixture | Positive result | Negative / boundary result |
|---|---|---|---|---|
| PT-001 | ARBORA-FLEET-R002 | `tests/fleet/test_versioned_definitions_served.py::test_catalog_reload_admits_compatible_update` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-002 | ARBORA-FLEET-R002.3 | `tests/fleet/test_versioned_definitions.py::test_nested_definition_round_trip_and_refusals` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-003 | ARBORA-FLEET-R002.4 | `tests/fleet/test_versioned_definitions.py::test_admit_definition_rules` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-004 | ARBORA-FLEET-R002.5 | `tests/fleet/test_versioned_definitions_served.py::test_onboard_calls_admission_before_import` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-005 | ARBORA-FLEET-R002.6 | `tests/fleet/test_versioned_definitions.py::test_each_refusal_code_leaves_generation_unchanged` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-006 | ARBORA-FLEET-R002.7 | `tests/fleet/test_versioned_definitions_served.py::test_receipt_names_consumed_definition` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-007 | ARBORA-FLEET-R003 | `tests/fleet/test_write_back_restart.py::test_write_back_survives_restart` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-008 | ARBORA-FLEET-R003.10 | `tests/fleet/test_repository_source_effect_served.py::test_restart_replay` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-009 | ARBORA-FLEET-R003.2 | `tests/api/test_write_back_ops.py::test_preview_commit_replay_and_refusals` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-010 | ARBORA-FLEET-R003.5 | `tests/fleet/test_repository_source_effect_served.py::test_request_binding` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-011 | ARBORA-FLEET-R003.6 | `tests/fleet/test_repository_source_effect_served.py::test_trusted_composition` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-012 | ARBORA-FLEET-R003.7 | `tests/fleet/test_repository_source_effect_served.py::test_commit_binding` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-013 | ARBORA-FLEET-R003.8 | `tests/fleet/test_repository_source_effect_served.py::test_actual_effect_readback` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-014 | ARBORA-FLEET-R003.9 | `tests/fleet/test_repository_source_effect_served.py::test_refusal_parity` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-015 | ARBORA-FLEET-R005 | `tests/fleet/test_discovery_distribution_provisioning.py::test_a2a_task_routes_through_work_item` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-016 | ARBORA-FLEET-R006 | `tests/fleet/test_no_harvest_remains.py::test_baseline_is_zero` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-017 | ARBORA-FLEET-R006.3 | `tests/fleet/test_harvest_inventory.py::test_removed_symbols_absent` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-018 | ARBORA-FLEET-R006.3.2 | `tests/fleet/test_harvest_inventory.py::test_harvest_resource_bodies_absent` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-019 | ARBORA-FLEET-R006.3.3 | `tests/fleet/test_harvest_inventory.py::test_deadline_helpers_absent` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-020 | ARBORA-FLEET-R006.3.4 | `tests/fleet/test_harvest_inventory.py::test_harvest_specs_absent` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-021 | ARBORA-FLEET-R006.4 | `tests/fleet/test_harvest_inventory.py::test_no_harvest_named_symbol` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-022 | ARBORA-FLEET-R007 | `tests/mcp/test_fastmcp4_native.py::test_served_bridge_native_primitives` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-023 | ARBORA-FLEET-R007.2 | `tests/mcp_server/test_arbora_surface_native_primitives.py::test_backing_surface_exposes_prompts_resources_and_templates` | The result the row states holds. | Each refusal the row states is returned. |
| PT-024 | ARBORA-FLEET-R008 | `tests/fleet/test_feed_catalog_served.py::test_feed_events_sanitized_and_tenant_scoped` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-025 | ARBORA-FLEET-R009 | `tests/a2a/test_run_admission_capacity_served.py::test_evaluate_commit_publish_with_capacity` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-027 | ARBORA-FLEET-R012.1 | `tests/api/test_registry_factory.py::test_engine_operations_come_from_served_descriptors` | The result the row states holds. | Each refusal the row states is returned. |
| PT-028 | ARBORA-FLEET-R015.2 | `tests/fleet/test_plan_confirmation_relay.py::test_destructive_relay_answers_from_confirmed_plan` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-029 | ARBORA-FLEET-R019 | `tests/api/test_policy_eunomia.py::test_discover_load_call_modes` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-030 | ARBORA-FLEET-R019.1 | `tests/fleet/test_certified_workflow_served.py::test_workflow_admission_uses_policy_gate` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-031 | ARBORA-FLEET-R021 | `tests/fleet/test_multiplexer_runtime_policy.py::test_exact_scope_and_unknown_tool_denied` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-032 | ARBORA-FLEET-R021.1 | `tests/fleet/test_certified_workflow_served.py::test_revoked_grant_stops_later_calls` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-033 | ARBORA-FLEET-R022 | `tests/fleet/test_catalog_replay.py::test_replay_twice_same_state` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-034 | ARBORA-FLEET-R024 | `tests/fleet/test_fleet_ops_served.py::test_reconcile_scale_and_watch_served` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-035 | ARBORA-FLEET-R024.10 | `tests/fleet/test_provisioning_producer_binding.py::test_agents_run_reaches_the_allocation_producer` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-036 | ARBORA-FLEET-R024.11 | `tests/fleet/test_provisioning_aggregation.py::test_aggregation_reads_real_fleet_receipts` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-037 | ARBORA-FLEET-R024.4 | `tests/fleet/test_provisioned_capacity.py::test_request_result_round_trip` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-038 | ARBORA-FLEET-R024.5 | `tests/fleet/test_provisioned_capacity_served.py::test_two_hundred_concurrent_instances` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-039 | ARBORA-FLEET-R024.6 | `tests/fleet/test_provisioned_capacity_served.py::test_agents_run_reaches_provisioner_and_consumer` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-040 | ARBORA-FLEET-R024.7 | `tests/fleet/test_provisioned_capacity_served.py::test_refusals_allocate_nothing` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-041 | ARBORA-FLEET-R024.8 | `tests/fleet/test_provisioned_capacity_served.py::test_counters_reconcile_with_runtime` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-042 | ARBORA-FLEET-R024.9 | `tests/fleet/test_provisioned_capacity_served.py::test_matrix_two_hundred_refusal_replay_interrupt` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-043 | ARBORA-FLEET-R027 | `tests/fleet/test_fleet_onboarding.py::test_full_onboarding_matrix` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-044 | ARBORA-FLEET-R027.1 | `tests/fleet/test_discovery_distribution_provisioning.py::test_receipt_binds_all_phases` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-045 | ARBORA-FLEET-R027.2 | `tests/fleet/test_discovery_distribution_provisioning.py::test_graph_and_agent_agree_before_success` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-046 | ARBORA-FLEET-R027.3 | `tests/fleet/test_discovery_distribution_provisioning.py::test_one_request_traverses_discovery_to_skill` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-047 | ARBORA-FLEET-R027.4 | `tests/fleet/test_discovery_distribution_provisioning.py::test_denials_have_no_effect` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-048 | ARBORA-FLEET-R027.5 | `tests/fleet/test_discovery_distribution_provisioning.py::test_evidence_proves_identity_consumption` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-049 | ARBORA-FLEET-R027.6 | `tests/fleet/test_discovery_distribution_provisioning.py::test_full_sequence_with_denial_restart_duplicate` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-050 | ARBORA-FLEET-R033 | `tests/gateway/test_servers_reader.py::test_servers_scoped_by_tenant_and_principal` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-051 | ARBORA-FLEET-R033.2 | `tests/gateway/test_servers_reader.py::test_refusals_leak_no_records` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-052 | ARBORA-FLEET-R034 | `tests/fleet/test_admission_hot_path.py::test_unsafe_ownerless_and_complete` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-053 | ARBORA-FLEET-R034.1 | `tests/fleet/test_admission_models.py::test_required_fields` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-054 | ARBORA-FLEET-R034.10 | `tests/fleet/test_certified_workflow_served.py::test_refusal_codes_and_no_effect` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-055 | ARBORA-FLEET-R034.11 | `tests/fleet/test_certified_workflow_served.py::test_trace_orders_atomic_before_composed` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-056 | ARBORA-FLEET-R034.12 | `tests/fleet/test_certified_workflow_served.py::test_allowed_denied_stale` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-057 | ARBORA-FLEET-R034.13 | `tests/fleet/test_skill_upgrade_served.py::test_compatible_breaking_and_migrated_upgrades` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-058 | ARBORA-FLEET-R034.14 | `tests/fleet/test_certified_workflow_served.py::test_attestation_consumed_by_digest` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-059 | ARBORA-FLEET-R034.15 | `tests/fleet/test_certified_workflow_served.py::test_attestation_matrix` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-060 | ARBORA-FLEET-R034.2 | `tests/fleet/test_admission_models.py::test_default_policies_pass_and_fail` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-061 | ARBORA-FLEET-R034.3 | `tests/fleet/test_admission_wiring.py::test_policies_run_before_effect` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-062 | ARBORA-FLEET-R034.4 | `tests/fleet/test_admission_wiring.py::test_refusal_names_field_or_limit` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-063 | ARBORA-FLEET-R034.5 | `tests/fleet/test_admission_wiring.py::test_trace_records_digest_policy_fields` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-064 | ARBORA-FLEET-R034.7 | `tests/fleet/test_admission_models.py::test_bindings_and_cycle_refusal` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-065 | ARBORA-FLEET-R034.8 | `tests/fleet/test_certified_workflow_served.py::test_stale_dependency_or_denied_tool_blocks_all` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-066 | ARBORA-FLEET-R034.9 | `tests/fleet/test_certified_workflow_served.py::test_agents_run_reaches_gate_before_execution` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-067 | ARBORA-FLEET-R036 | `tests/fleet/test_connect_contract_served.py::test_first_connect_and_list_changed_reimport_only_changed` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-068 | ARBORA-FLEET-R036.1 | `tests/fleet/test_connect_contract.py::test_contract_record_round_trips` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-069 | ARBORA-FLEET-R036.2 | `tests/fleet/test_connect_contract.py::test_only_changed_resources_import` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-070 | ARBORA-FLEET-R036.3 | `tests/fleet/test_connect_contract.py::test_list_changed_reaches_onboard` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-071 | ARBORA-FLEET-R036.4 | `tests/fleet/test_connect_contract.py::test_contract_refusals` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-072 | ARBORA-FLEET-R036.5 | `tests/fleet/test_connect_contract.py::test_status_reports_contract` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-073 | ARBORA-FLEET-R037 | `tests/fleet/test_job_loads_served.py::test_find_job_lazily_loads_answered_tools` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-074 | ARBORA-FLEET-R037.1 | `tests/fleet/test_job_loads.py::test_job_load_round_trips` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-075 | ARBORA-FLEET-R037.2 | `tests/fleet/test_job_loads.py::test_loads_only_answered_tools` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-076 | ARBORA-FLEET-R037.3 | `tests/fleet/test_job_loads.py::test_find_job_reaches_load_tools` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-077 | ARBORA-FLEET-R037.4 | `tests/fleet/test_job_loads.py::test_job_load_refusals` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-078 | ARBORA-FLEET-R037.5 | `tests/fleet/test_job_loads.py::test_result_cites_decision` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-079 | ARBORA-FLEET-R038 | `tests/architecture/test_protocol_roles.py::test_no_second_role_implementation` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-080 | ARBORA-FLEET-R039 | `tests/fleet/test_domain_pack_served.py::test_domain_pack_read_composes_engine_methods` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-081 | ARBORA-FLEET-R039.1 | `tests/api/test_domain_pack_contract.py::test_request_and_result_fields` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-082 | ARBORA-FLEET-R039.2 | `tests/api/test_domain_pack_contract.py::test_result_equals_three_engine_responses` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-083 | ARBORA-FLEET-R039.3 | `tests/api/test_domain_pack_contract.py::test_served_tool_reaches_three_engine_methods` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-084 | ARBORA-FLEET-R039.4 | `tests/api/test_domain_pack_contract.py::test_refusals_carry_stable_codes` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-085 | ARBORA-FLEET-R039.5 | `tests/api/test_domain_pack_contract.py::test_result_carries_digest_and_request_ids` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-086 | ARBORA-FLEET-R040.2 | `tests/fleet/test_relay_read_restart.py::test_relay_read_survives_child_restart` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-185 | ARBORA-FLEET-R040.3 | `tests/fleet/test_fleet_census_summary.py::test_summary_pages_every_connector_with_pack_status`, `::test_per_server_read_matches_the_catalog_snapshot` and `::test_connector_redeploy_refreshes_its_schemas` | A summary page lists every registered connector with surface counts and pack status, including a server with no prompts; the per-server read matches the snapshot; after a redeploy the catalog serves the new tool schema. | A server absent from the snapshot answers `NOT_FOUND` with its pack status, never an empty catalog. |
| PT-087 | ARBORA-FLEET-R041 | `tests/fleet/test_auto_onboard_served.py::test_register_then_release_serves_all_surfaces_without_manual_step` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-088 | ARBORA-FLEET-R041.1 | `tests/fleet/test_auto_onboard.py::test_trigger_and_counts_round_trip` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-089 | ARBORA-FLEET-R041.17.1 | `tests/fleet/test_catalog_graph.py::test_onboarding_writes_owner_version_hops_and_schema_nodes` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-293 | ARBORA-FLEET-R041.17.2 | `tests/fleet/test_catalog_graph.py::test_a_refused_catalog_write_fails_the_connector_with_its_code` | The state and the code reach the report and the refusal codes. | The connector is not onboarded. |
| PT-294 | ARBORA-FLEET-R041.17.3 | `tests/fleet/test_catalog_graph.py::test_a_resource_serves_the_class_its_own_ontology_declares`, `tests/fleet/test_catalog_graph.py::test_a_source_without_a_class_is_no_data_resource_and_is_named`, `tests/fleet/test_catalog_graph.py::test_the_catalog_of_a_published_connector_names_only_known_terms` | Each data resource names one class that exists. | A source without one class is not written and is named. |
| PT-090 | ARBORA-FLEET-R041.19 | `tests/fleet/test_auto_onboard.py::test_commit_then_projection_failure_names_code_and_graph_and_reprojects_once` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-091 | ARBORA-FLEET-R041.2 | `tests/fleet/test_auto_onboard.py::test_registration_and_release_start_one_pass_each` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-092 | ARBORA-FLEET-R041.20 | `tests/fleet/test_auto_onboard.py::test_pass_longer_than_authority_lifetime_renews_between_imports` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-093 | ARBORA-FLEET-R041.21 | `tests/fleet/test_catalog_attest.py::test_attest_key_changes_when_the_published_component_moves` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-094 | ARBORA-FLEET-R041.3 | `tests/fleet/test_auto_onboard.py::test_every_trigger_reaches_the_one_onboard_function` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-095 | ARBORA-FLEET-R041.4 | `tests/fleet/test_auto_onboard.py::test_orphan_refusal_marks_contract_rejected_and_admits_no_tools` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-096 | ARBORA-FLEET-R041.5 | `tests/fleet/test_auto_onboard.py::test_status_reports_counts_digests_receipt_and_reason` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-097 | ARBORA-FLEET-R042 | `tests/fleet/test_source_approval_served.py::test_onboarded_read_contract_serves_rows_and_held_contract_serves_none` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-098 | ARBORA-FLEET-R042.1 | `tests/fleet/test_source_approval.py::test_decision_round_trips` | The result the row states holds. | Each refusal the row states is returned. |
| PT-099 | ARBORA-FLEET-R042.2 | `tests/fleet/test_source_approval.py::test_read_only_admitted_contract_is_approved_and_write_contract_is_held` | The result the row states holds. | Each refusal the row states is returned. |
| PT-100 | ARBORA-FLEET-R042.3 | `tests/fleet/test_source_approval.py::test_onboard_calls_policy_and_engine_registry_once` | The result the row states holds. | Each refusal the row states is returned. |
| PT-101 | ARBORA-FLEET-R042.4 | `tests/fleet/test_source_approval.py::test_secret_unknown_kind_write_and_outage_hold_the_mapping` | The result the row states holds. | Each refusal the row states is returned. |
| PT-102 | ARBORA-FLEET-R042.5 | `tests/fleet/test_source_approval.py::test_catalog_reports_approved_and_held_counts_with_reason` | The result the row states holds. | Each refusal the row states is returned. |
| PT-103 | ARBORA-FLEET-R043.1 | `tests/api/test_query_federation.py::test_view_names_connector_contract_and_mapping` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-104 | ARBORA-FLEET-R043.2 | `tests/api/test_query_federation.py::test_query_reports_virtual_sources_and_sources_op_lists_granted_ones` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-105 | ARBORA-FLEET-R043.3 | `tests/api/test_query_federation.py::test_rest_and_mcp_project_the_same_sources_operation` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-106 | ARBORA-FLEET-R043.4 | `tests/api/test_query_federation.py::test_ungranted_held_and_over_budget_sources_refuse_with_typed_codes` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-107 | ARBORA-FLEET-R043.5 | `tests/api/test_query_federation.py::test_audit_line_names_sources_and_holds_no_rows` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-108 | ARBORA-FLEET-R045 | `tests/fleet/test_ingest_worker_health.py::test_stopped_worker_is_unhealthy_and_running_worker_exposes_metrics` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-109 | ARBORA-FLEET-R051.2 | `tests/fleet/test_catalog_convergence.py::test_lagging_replica_reports_degraded_and_never_mixes` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-110 | ARBORA-FLEET-R051.2.1 | `tests/fleet/test_catalog_convergence_served.py::test_convergence_read_over_mcp` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-111 | ARBORA-FLEET-R052.1 | `tests/api/test_supply_chain_impact_served.py::test_report_shape_and_argument_refusals` | The result the row states holds. | Each refusal the row states is returned. |
| PT-112 | ARBORA-FLEET-R052.2 | `tests/api/test_supply_chain_impact_served.py::test_removing_a_connector_turns_its_source_into_an_abstention` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-113 | ARBORA-FLEET-R052.3 | `tests/api/test_sources_block.py::test_block_present_over_mcp_and_rest_and_missing_block_refused` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-114 | ARBORA-FLEET-R052.4.1 | `tests/fleet/test_competency_probes.py::test_graph_label_count_probe` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-115 | ARBORA-FLEET-R052.4.1 | `tests/fleet/test_orchestration_probes.py::test_probe_node_counts_by_label` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-116 | ARBORA-FLEET-R052.4.2 | `tests/fleet/test_orchestration_probes.py::test_probe_deploy_container_plan` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-117 | ARBORA-FLEET-R052.4.3 | `tests/fleet/test_orchestration_probes.py::test_probe_agent_library_listing` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-118 | ARBORA-FLEET-R052.4.4 | `tests/fleet/test_orchestration_probes.py::test_probe_why_intent_surface` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-119 | ARBORA-FLEET-R052.4.5 | `tests/fleet/test_orchestration_probes.py::test_probe_find_list_containers_tool` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-120 | ARBORA-FLEET-R052.4.6 | `tests/fleet/test_orchestration_probes.py::test_probe_delegate_list_containers` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-121 | ARBORA-FLEET-R052.5 | `tests/fleet/test_cq_xsrc_served.py::test_three_questions_over_http_and_mcp` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-122 | ARBORA-FLEET-R053 | `tests/fleet/test_smoke_sweep.py::test_sweep_records_rows_and_alerts_once_on_new_failure` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-123 | ARBORA-FLEET-R054 | `tests/fleet/test_connect_contract.py::test_seed_parts_reach_pack_import_on_the_main_shape` | The result the row states holds. | Each refusal the row states is returned. |
| PT-124 | ARBORA-FLEET-R055 | `tests/fleet/test_orchestration_probes.py::test_execution_answer_through_intent_surface` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-125 | ARBORA-FLEET-R056 | `tests/fleet/test_job_downtime_plan_intent.py::test_five_questions_through_intent_surface` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-126 | ARBORA-FLEET-R057 | `tests/fleet/test_source_executor_access_check.py::test_timeout_denies_every_record` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-127 | ARBORA-FLEET-R058 | `tests/fleet/test_data_prep_bootstrap.py::test_bootstrap_declares_each_capability_once` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-128 | ARBORA-FLEET-R059 | `tests/fleet/test_pinned_loads_served.py::test_pin_survives_restart_and_eviction` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-129 | ARBORA-FLEET-R059.1 | `tests/fleet/test_pin_store.py::test_pin_record_round_trips_and_cap_range` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-130 | ARBORA-FLEET-R059.2 | `tests/fleet/test_pinned_session_loads.py::test_pinned_skip_lru_and_idle_expiry` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-131 | ARBORA-FLEET-R059.3 | `tests/fleet/test_pin_store.py::test_eg_pin_store_survives_a_new_client` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-132 | ARBORA-FLEET-R059.4 | `tests/fleet/test_pinned_loads_wiring.py::test_pin_op_is_a_manage_op_and_adds_no_resident_tool` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-133 | ARBORA-FLEET-R059.5 | `tests/fleet/test_pinned_loads_authority.py::test_pin_needs_load_authority_and_call_uses_caller_credential` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-134 | ARBORA-FLEET-R059.6 | `tests/fleet/test_pinned_loads_authority.py::test_pin_refusals_carry_stable_codes` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-135 | ARBORA-FLEET-R059.7 | `tests/fleet/test_pinned_loads_status.py::test_find_and_status_flag_pinned_items` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-136 | ARBORA-FLEET-R059.8 | `tests/fleet/test_pinned_loads_admin.py::test_pin_audit_and_tenant_scoped_admin_view` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-137 | ARBORA-FLEET-R059.9 | `tests/fleet/test_pinned_loads_served.py::test_pin_survives_restart_and_eviction` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-138 | ARBORA-FLEET-R060 | `tests/fleet/test_fleet_coverage_served.py::test_missing_and_empty_connectors_fail_status` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-139 | ARBORA-FLEET-R060.1 | `tests/fleet/test_fleet_coverage.py::test_registry_maps_repo_to_server_key` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-140 | ARBORA-FLEET-R060.2 | `tests/fleet/test_fleet_coverage.py::test_missing_and_zero_tool_servers_are_reported` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-141 | ARBORA-FLEET-R060.3 | `tests/fleet/test_fleet_coverage_served.py::test_status_reports_coverage_and_strict_mode_refuses` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-142 | ARBORA-FLEET-R060.4 | `tests/fleet/test_fleet_coverage_served.py::test_each_offender_reason_is_named` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-192 | ARBORA-FLEET-R060.6 | `tests/fleet/test_fleet_coverage_served.py::test_an_unreadable_registry_names_its_cause_once` | The block and the strict refusal name the cause. | A repeated call does not log the cause again. |
| PT-143 | ARBORA-FLEET-R060.5 | `tests/fleet/test_fleet_coverage_served.py::test_missing_and_empty_connectors_fail_status` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-144 | ARBORA-FLEET-R061 | `tests/fleet/test_group_load_unload.py::test_group_load_and_unload_by_namespace` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-145 | ARBORA-FLEET-R062 | `tests/fleet/test_fleet_readiness_discovery.py::test_find_returns_partial_when_fleet_search_times_out` | The result the row states holds. | Each refusal the row states is returned. |
| PT-146 | ARBORA-FLEET-R063 | `tests/fleet/test_fleet_readiness_discovery.py::test_find_catalog_op_serves_list_catalog` | The result the row states holds. | Each refusal the row states is returned. |
| PT-193 | ARBORA-FLEET-R064.1 | `tests/fleet/test_onboarding_rejection_report.py::test_an_undecodable_rejection_still_names_every_violation` | Every violation of an undecodable rejection is named. | An answer that is not a rejection is not reinterpreted. |
| PT-147 | ARBORA-FLEET-R064 | `tests/fleet/test_fleet_readiness_discovery.py::test_onboarding_failure_names_step_and_engine_code` | The result the row states holds. | Each refusal the row states is returned. |
| PT-148 | ARBORA-FLEET-R065 | `tests/fleet/test_subsystem_health.py::test_wedged_subsystem_is_reported_alone` | The result the row states holds. | Each refusal the row states is returned. |
| PT-149 | ARBORA-FLEET-R066 | `tests/fleet/test_subsystem_health.py::test_load_summary_verdict` | The result the row states holds. | Each refusal the row states is returned. |
| PT-150 | ARBORA-FLEET-R068 | `tests/fleet/test_large_tool_catalogs.py::test_a_real_paginating_server_is_read_over_the_wire` | The result the row states holds. | Each refusal the row states is returned. |
| PT-151 | ARBORA-FLEET-R069 | `tests/fleet/test_large_tool_catalogs.py::test_a_paged_catalog_of_twenty_thousand_tools_is_admitted_whole` | The result the row states holds. | Each refusal the row states is returned. |
| PT-152 | ARBORA-FLEET-R070 | `tests/fleet/test_large_tool_catalogs.py::test_the_explicit_refresh_reprobes_now_and_is_throttled` | The result the row states holds. | Each refusal the row states is returned. |
| PT-153 | ARBORA-FLEET-R071 | `tests/fleet/test_large_tool_catalogs.py::test_a_tool_new_since_the_cached_probe_is_callable_without_restart` | The result the row states holds. | Each refusal the row states is returned. |
| PT-154 | ARBORA-FLEET-R072 | `tests/fleet/test_large_tool_catalogs.py::test_an_engine_tool_item_has_its_schema_and_read_effect_without_a_probe` | The result the row states holds. | Each refusal the row states is returned. |
| PT-155 | ARBORA-FLEET-R073.2 | `tests/fleet/test_tool_row_reader.py::test_probe_memory_is_flat_in_catalog_size` | The result the row states holds. | Each refusal the row states is returned. |
| PT-194 | ARBORA-FLEET-R073.1 | `tests/fleet/test_epistemic_catalog_adapter.py::test_search_by_server_and_name_reaches_the_engine_on_the_main_shape` | The server and name filters reach the engine request. | Each refusal the row states is returned. |
| PT-156 | ARBORA-FLEET-R068.1 | `tests/fleet/test_large_tool_catalogs.py::test_prompts_resources_and_templates_page_like_tools` | The result the row states holds. | Each refusal the row states is returned. |
| PT-157 | ARBORA-FLEET-R070.1 | `tests/fleet/test_large_tool_catalogs.py::test_a_refresh_drops_tools_prompts_and_skills_the_server_no_longer_serves` | The result the row states holds. | Each refusal the row states is returned. |
| PT-158 | ARBORA-FLEET-R074 | `tests/fleet/test_large_tool_catalogs.py::test_find_ranks_the_named_system_and_object_first_in_a_large_catalog` | The result the row states holds. | Each refusal the row states is returned. |
| PT-159 | ARBORA-FLEET-R075 | `tests/fleet/test_large_tool_catalogs.py::test_a_call_slower_than_the_connect_budget_completes` | The result the row states holds. | Each refusal the row states is returned. |
| PT-160 | ARBORA-FLEET-R076 | `tests/fleet/test_large_tool_catalogs.py::test_a_rendered_prompt_keeps_every_content_block_and_the_role_meta` | The result the row states holds. | Each refusal the row states is returned. |
| PT-161 | ARBORA-FLEET-R076.1 | `tests/fleet/test_large_tool_catalogs.py::test_a_templated_skill_file_is_admitted_and_traversal_is_not` | The result the row states holds. | Each refusal the row states is returned. |
| PT-162 | ARBORA-FLEET-R077 | `tests/fleet/test_large_tool_catalogs.py::test_a_cancelled_child_result_is_a_typed_confirmation_refusal` | The result the row states holds. | Each refusal the row states is returned. |
| PT-163 | ARBORA-FLEET-R078 | `tests/mcp_server/test_catalog_warmup.py::test_boot_returns_while_the_catalog_composition_is_still_running` | The result the row states holds. | Each refusal the row states is returned. |
| PT-164 | ARBORA-FLEET-R080 | `tests/fleet/test_onboarding_machine.py::test_identity_provider_blip_does_not_strand_connectors` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-165 | ARBORA-FLEET-R080.1 | `tests/fleet/test_onboarding_machine.py::test_legal_edge` (planned, one id per edge), `::test_every_illegal_pair_is_refused` (planned), `::test_held_is_read_from_the_event_not_the_message` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-166 | ARBORA-FLEET-R080.2 | `tests/fleet/test_onboarding_machine.py::test_identity_provider_blip_does_not_strand_connectors` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-167 | ARBORA-FLEET-R080.3 | `tests/ontology/test_onboarding_machine_description.py::test_classes_roll_up_to_the_core_classes` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-178 | ARBORA-FLEET-R080.4 | `tests/fleet/test_onboarding_machine.py::test_handshake_to_status_runs_through_the_machine` (planned), `::test_no_site_writes_a_state_string` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-168 | ARBORA-FLEET-R081 | `tests/fleet/test_catalog_serving_machine.py::test_failed_first_read_is_cold_not_empty` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-169 | ARBORA-FLEET-R081.1 | `tests/fleet/test_catalog_serving_machine.py::test_legal_edge` (planned, one id per edge), `::test_every_illegal_pair_is_refused` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-170 | ARBORA-FLEET-R081.2 | `tests/fleet/test_catalog_serving_machine.py::test_readiness_flags_are_functions_of_state` (planned, one id per state) | The result the row states holds. | Each refusal the row states is returned. |
| PT-171 | ARBORA-FLEET-R081.3 | `tests/ontology/test_catalog_machine_description.py::test_classes_roll_up_to_the_core_classes` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-177 | ARBORA-FLEET-R081.4 | `tests/fleet/test_catalog_serving_machine.py::test_served_failed_first_read_reports_cold_in_status` (planned), `::test_only_transition_writes_catalog_state` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-172 | ARBORA-FLEET-R082 | `tests/control_plane/test_connector_state_machine.py::test_denied_never_becomes_approved_without_a_new_decision` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-173 | ARBORA-FLEET-R082.1 | `tests/control_plane/test_connector_state_machine.py::test_legal_edge` (planned, one id per edge), `::test_every_illegal_pair_is_refused` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-174 | ARBORA-FLEET-R082.2 | `tests/control_plane/test_connector_state_machine.py::test_denied_never_becomes_approved_without_a_new_decision` (planned), `::test_projection_maps_each_decision_state` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-176 | ARBORA-FLEET-R082.3 | `tests/ontology/test_connector_machine_description.py::test_classes_roll_up_to_the_core_classes` (planned), `tests/control_plane/test_connector_state_machine.py::test_served_quarantine_cannot_be_enabled_directly` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-179 | ARBORA-FLEET-R083 | Rollup closes when `.1` to `.5` pass. Root test: `tests/fleet/test_ranking_port.py::test_every_ranking_site_asks_the_port_and_falls_back_to_the_floor` (L2). | The result the row states holds. | Each refusal the row states is returned. |
| PT-180 | ARBORA-FLEET-R083.1 | `tests/fleet/test_ranking_port.py::test_floor_orders_like_the_r074_ranker`, `tests/fleet/test_ranking_port.py::test_abstention_error_and_timeout_answer_the_floor_order` and `tests/fleet/test_ranking_port.py::test_a_medulla_order_is_used_when_offered` (L2). | The result the row states holds. | Each refusal the row states is returned. |
| PT-181 | ARBORA-FLEET-R083.2 | `tests/mcp_server/test_intent_resolution_ranking.py::test_intent_actions_are_ordered_by_the_ranking_port` and `tests/api/test_resolve_ranking.py::test_top_k_clamps_after_the_port_order` (L2). | The result the row states holds. | Each refusal the row states is returned. |
| PT-182 | ARBORA-FLEET-R083.3 | `tests/fleet/test_large_tool_catalogs.py::test_find_ranks_the_named_system_and_object_first_through_the_port` and `tests/fleet/test_large_tool_catalogs.py::test_candidate_set_is_bounded_before_the_port_call` (L2). | The result the row states holds. | Each refusal the row states is returned. |
| PT-183 | ARBORA-FLEET-R083.4 | `tests/architecture/test_single_ranking_floor.py::test_no_scoring_function_exists_outside_the_floor` (L2). | The result the row states holds. | Each refusal the row states is returned. |
| PT-184 | ARBORA-FLEET-R083.5 | `tests/fleet/test_ranking_served.py::test_find_uses_the_engine_order_and_degrades_to_the_floor` (L3). | The result the row states holds. | Each refusal the row states is returned. |
| PT-186 | ARBORA-FLEET-R084 | `tests/fleet/test_city_layout_served.py::test_city_layout_serves_the_engine_envelope_and_refuses_unbound` (L3: HTTP and MCP) | The result the row states holds. | Each refusal the row states is returned. |
| PT-187 | ARBORA-FLEET-R085 | `tests/fleet/test_sandbox_fleet_served.py::test_catalog_list_returns_sandbox_connectors_and_tools` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-188 | ARBORA-FLEET-R085.1 | `tests/fleet/test_onboard_fleet_report.py::test_exit_status_follows_the_declared_sandbox_set` | The result the row states holds. | Each refusal the row states is returned. |
| PT-189 | ARBORA-FLEET-R086 | `tests/fleet/test_city_chunk_served.py::test_chunk_read_serves_the_engine_envelope_and_refuses_unbound` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-190 | ARBORA-FLEET-R087 | `tests/fleet/test_city_edit_layer_served.py::test_edit_layer_round_trips_with_actor_and_refuses_collisions` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-191 | ARBORA-FLEET-R088 | `tests/fleet/test_city_rules_served.py::test_rules_serve_registry_growth_and_seed_from_the_engine` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-195 | ARBORA-FLEET-R024.19 | `tests/fleet/scaling/test_scale_execution_machine.py::test_execution_legal_edge_succeeds`, `::test_execution_every_illegal_pair_is_refused_and_the_record_is_unchanged` and `::test_only_the_execution_transition_writes_the_state_field` | The result the row states holds. | Each refusal the row states is returned. |
| PT-196 | ARBORA-FLEET-R024.20 | `tests/fleet/scaling/test_scale_authority_execution_machine.py::test_authority_execution_legal_edge_succeeds`, `::test_authority_execution_every_illegal_pair_is_refused_and_unchanged` and `::test_authority_execution_transition_keeps_the_record_validators` | The result the row states holds. | Each refusal the row states is returned. |
| PT-197 | ARBORA-FLEET-R090 | `tests/api/test_fleet_city_ops.py::test_city_classes_serves_classes_closure_capabilities_and_tool_count` (L2) |
| PT-198 | ARBORA-FLEET-R091 | `tests/fleet/test_child_machines.py::test_child_legal_edge_succeeds`, `::test_child_every_illegal_pair_is_refused_and_the_state_is_unchanged` and `::test_only_fire_and_init_write_the_state_fields` | The result the row states holds. | Each refusal the row states is returned. |
| PT-199 | ARBORA-FLEET-R091.1 | `tests/fleet/test_child_machines.py::test_breaker_legal_edge_succeeds` and `::test_breaker_every_illegal_pair_is_refused_and_the_state_is_unchanged` | The result the row states holds. | Each refusal the row states is returned. |
| PT-247 | ARBORA-FLEET-R085.2 | `tests/fleet/test_sandbox_fleet_profile_roles.py::test_profile_has_one_entry_per_manifest_role_and_refuses_gaps` | The result the row states holds. | Each refusal the row states is returned. |
| PT-200 | ARBORA-FLEET-R092.1 | `tests/mcp_server/test_find_examples.py::test_every_registered_op_example_validates_against_its_schema` | The result the row states holds. | Each refusal the row states is returned. |
| PT-201 | ARBORA-FLEET-R092.2 | `tests/mcp_server/test_refusal_names_the_fix.py::test_missing_misplaced_and_enum_refusals_carry_the_fix` | The result the row states holds. | Each refusal the row states is returned. |
| PT-202 | ARBORA-FLEET-R092.3 | `tests/mcp_server/test_intent_resolution_candidates.py::test_clear_intent_resolves_and_ambiguous_intent_ranks_with_examples` | The result the row states holds. | Each refusal the row states is returned. |
| PT-203 | ARBORA-FLEET-R092.4 | `tests/mcp_server/test_preview_states_resubmit.py::test_preview_resubmit_call_executes_unchanged` | The result the row states holds. | Each refusal the row states is returned. |
| PT-204 | ARBORA-FLEET-R092.5 | `tests/mcp_server/test_tool_descriptions_bounded.py::test_descriptions_fit_the_bound_and_lead_with_an_example` | The result the row states holds. | Each refusal the row states is returned. |
| PT-205 | ARBORA-FLEET-R092.6 | `tests/evals/test_dedicated_tool_rule.py::test_family_below_threshold_twice_is_listed_and_one_miss_is_not` | The result the row states holds. | Each refusal the row states is returned. |
| PT-206 | ARBORA-FLEET-R093.1 | `tests/evals/test_task_format.py::test_valid_task_loads_and_each_schema_fault_is_named` | The result the row states holds. | Each refusal the row states is returned. |
| PT-207 | ARBORA-FLEET-R093.2 | `tests/evals/test_suite_coverage.py::test_an_uncovered_family_or_area_fails_and_names_itself` | The result the row states holds. | Each refusal the row states is returned. |
| PT-208 | ARBORA-FLEET-R093.3 | `tests/evals/test_sandbox_only.py::test_a_non_sandbox_target_is_refused_before_any_model_call` | The result the row states holds. | Each refusal the row states is returned. |
| PT-209 | ARBORA-FLEET-R093.4 | `tests/evals/test_seed_suite.py::test_every_area_has_a_task_that_passes_with_a_scripted_oracle_client` | The result the row states holds. | Each refusal the row states is returned. |
| PT-210 | ARBORA-FLEET-R094.1 | `tests/evals/test_profile.py::test_profile_names_env_variables_not_endpoints_and_faults_are_typed` | The result the row states holds. | Each refusal the row states is returned. |
| PT-211 | ARBORA-FLEET-R094.2 | `tests/evals/test_scoring.py::test_each_failure_kind_is_classified_from_a_recorded_transcript` | The result the row states holds. | Each refusal the row states is returned. |
| PT-212 | ARBORA-FLEET-R094.3 | `tests/evals/test_replay_report.py::test_replay_is_byte_identical_and_a_stale_suite_is_refused` | The result the row states holds. | Each refusal the row states is returned. |
| PT-213 | ARBORA-FLEET-R094.4 | `tests/evals/test_report_contract.py::test_report_validates_against_the_published_schema_and_lists_regressions` | The result the row states holds. | Each refusal the row states is returned. |
| PT-214 | ARBORA-FLEET-R094.5 | `tests/evals/test_run_machine.py::test_every_legal_edge_and_each_illegal_edge_is_refused` | The result the row states holds. | Each refusal the row states is returned. |
| PT-215 | ARBORA-FLEET-R095 | `tests/fleet/test_fleet_servers_tools.py::test_servers_lists_every_server_with_pack_and_reachability`, `::test_servers_query_filters_name_and_pages`, `::test_tools_pages_name_verb_and_fingerprint` and `::test_tools_of_an_unknown_server_is_not_found` | Servers list with pack status and reachability; tools page with verb and fingerprint. | An unknown or empty server is `NOT_FOUND` with its pack status. |
| PT-216 | ARBORA-FLEET-R096 | `tests/fleet/test_unadmitted_serving.py::test_probed_server_without_a_pack_is_served_under_caller_credentials`, `::test_unreachable_server_is_not_served`, `::test_rejection_code_is_the_engines_own_or_the_exception_type` | An unadmitted reachable server is served under caller credentials; the rejection code is kept. | An unreachable server is not served. |
| PT-217 | ARBORA-FLEET-R052.6 | `tests/api/test_research_evidence_served.py::test_report_shape_and_method_absent_refusal` (planned) | The result the row states holds. | Each refusal the row states is returned. |
| PT-218 | ARBORA-FLEET-R097 | `tests/gateway/test_catalog_writer_citation.py::test_the_named_writer_module_exists` (planned) | The module named by the `registry_api.py` docstring resolves at the pinned meristem revision. | A dangling writer citation fails the check; the reader contracts stay unchanged. |
| PT-219 | ARBORA-FLEET-R098 | `tests/gateway/test_skill_graphs_kind.py::test_the_catalog_page_lists_graph_skills_with_domain_and_tags` (planned) | Engine skill rows of graph and non-graph skills yield a `skill_graphs` page of the graph skills with `domain` and `tags`. | Non-graph skill rows never appear on the page, and a row without `domain` or `tags` shows them empty, never guessed. |
| PT-220 | ARBORA-FLEET-R041.20.1 | `tests/security/test_process_authority.py::test_lease_authority_renews_a_near_expiry_lease_once`, `tests/fleet/test_auto_onboard.py::test_onboard_fleet_wires_the_session_lease_as_the_renew_authority`, `tests/fleet/test_fleet_onboarding.py::test_service_wires_the_authority_renew_hook_into_the_pass` (planned) | A production pass whose session holds a credential lease renews it before the next import when it nears expiry, and the fleet warm-up pass drives the host authority supervisor. | A session without a lease constructs without the hook; a terminal lease raises naming its state and never renews. |
| PT-241 | ARBORA-FLEET-R121 | `tests/core/test_capability_binding.py`, `tests/api/test_research_web_backends.py`, `tests/inventory/test_probes.py::test_missing_capability_refuses_typed_before_any_call`, `tests/messaging/test_alert_operation.py`, `tests/mcp_server/test_legacy_action_parity.py::test_a_capability_mapped_action_binds_its_provider_or_refuses_typed` |
| PT-242 | ARBORA-FLEET-R122 | `tests/gateway/test_config.py::test_a_connector_without_an_admitted_card_has_no_widget`, `tests/identity/test_resource_protocol_access.py::test_enforcement_is_declared_by_an_admitted_connector_never_by_name` |
| PT-243 | ARBORA-FLEET-R123 | `tests/fleet/test_connector_lifecycle_served.py::test_an_unknown_connector_lives_its_whole_life_beside_a_second_one`, `::test_a_declaration_is_not_served_before_the_engine_admits_the_release` |
| PT-244 | ARBORA-FLEET-R124 | `tests/test_check_connector_names.py::test_a_planted_name_fails_and_the_name_comes_from_the_registry`, `::test_docstrings_and_longer_tokens_are_not_findings`, `::test_a_missing_registry_cannot_run_and_never_passes_in_ci`, `::test_a_registered_repository_name_forbids_its_served_forms`, `::test_the_listing_holds_every_module_on_disk_and_no_cache` |
| PT-245 | ARBORA-FLEET-R125 | `tests/fleet/test_connector_lifecycle_served.py::test_an_unknown_connector_lives_its_whole_life_beside_a_second_one` |
| PT-246 | ARBORA-FLEET-R126 | `tests/core/test_capability_binding.py::test_a_self_declared_priority_never_hijacks_a_sensitive_capability`, `::test_the_operators_choice_decides_and_is_ignored_once_the_connector_is_gone`, `::test_an_unadmitted_server_never_provides_a_sensitive_capability`, `tests/test_environment_reads.py::test_a_connector_url_family_reads_only_prefixes_a_declared_card_names` |
| PT-290 | ARBORA-FLEET-R129 | `tests/api/test_secrets_sync.py::test_a_stored_key_is_kept_and_only_a_missing_key_is_written`, `::test_no_secret_value_appears_in_any_result_or_refusal`, `::test_a_store_failure_writes_nothing_more` | Seeding writes only what is missing and exposes no value. |

## Row test entries

- `ARBORA-FLEET-R040.4`: `tests/fleet/test_delegated_prompt_system_prompt.py::test_a_delegated_task_runs_with_the_connector_prompt_as_system_prompt` (planned; the composed system prompt equals the bytes `prompts/get` returns; a prompt-less connector keeps the host default and the surface gap count)
- `ARBORA-FLEET-R041.22`: `tests/fleet/test_built_connector_admission.py::test_a_built_connector_enters_the_fleet_only_through_admission` (planned; the pack is absent from the catalog before approval and listed with its served surfaces after admission)
| PT-227 | ARBORA-FLEET-R101 | `tests/fleet/test_external_servers.py::test_both_classes_side_by_side_through_one_door` | Rollup: both server classes (rollup). | Closes with its children. |
| PT-228 | ARBORA-FLEET-R101.1 | `tests/fleet/test_external_servers.py::test_unregistered_and_unread_servers_are_pending_and_not_callable`, `tests/fleet/test_external_servers.py::test_a_connector_cannot_be_admitted_as_external`, `tests/fleet/test_external_servers.py::test_a_server_serving_connector_resources_is_refused_not_promoted` | Behavior: the class is decided before any connection. | Each refusal of the row leaves the record and the connection unchanged. |
| PT-229 | ARBORA-FLEET-R101.2 | `tests/fleet/test_external_servers.py::test_admission_records_the_operator_and_an_update_voids_it`, `tests/fleet/test_external_attended.py::test_the_unattended_list_decides_which_write_tools_need_approval`, `tests/fleet/test_external_attended.py::test_unattended_never_covers_a_destructive_or_unknown_tool`, `tests/fleet/test_external_attended.py::test_every_direct_path_refuses_a_write_tool_the_list_does_not_cover`, `tests/fleet/test_external_attended.py::test_a_listed_write_tool_runs_unattended_and_ignoring_the_list_would_break_it`, `tests/fleet/test_external_attended.py::test_the_catalog_marks_the_item_and_the_effect_pipeline_asks_for_a_plan` | Behavior: an operator admits a pending server as external. | Each refusal of the row leaves the record and the connection unchanged. |
| PT-230 | ARBORA-FLEET-R101.3 | `tests/fleet/test_external_servers.py::test_a_changed_description_holds_the_tool_until_reapproved`, `tests/fleet/test_external_servers.py::test_a_held_tool_is_not_served_until_reapproved`, `tests/fleet/test_external_attended.py::test_changed_instructions_hold_the_server_like_a_changed_tool`, `tests/fleet/test_external_attended.py::test_changed_instructions_return_every_tool_of_the_server_to_pending`, `tests/fleet/test_external_attended.py::test_an_external_probe_keeps_its_rows_resident_when_the_engine_reader_is_bound` | Behavior: a changed definition holds its tool. | Each refusal of the row leaves the record and the connection unchanged. |
| PT-231 | ARBORA-FLEET-R101.4 | `tests/fleet/test_external_servers.py::test_declared_auth_accepts_none_header_oauth_and_refuses_a_literal_secret` | Behavior: the operator declares the upstream auth. | Each refusal of the row leaves the record and the connection unchanged. |
| PT-232 | ARBORA-FLEET-R101.5 | `tests/fleet/test_external_servers.py::test_pending_server_receives_no_request_and_is_not_callable`, `tests/fleet/test_external_servers.py::test_external_server_gets_only_its_declared_credential_on_every_request`, `tests/fleet/test_external_servers.py::test_auth_none_external_server_receives_no_credential_at_all`, `tests/fleet/test_external_servers.py::test_redirect_never_carries_a_declared_credential_to_another_host` | Rule: no arbora or caller credential reaches a non-connector. | Each refusal of the row leaves the record and the connection unchanged. |
| PT-233 | ARBORA-FLEET-R101.6 | `tests/fleet/test_external_servers.py::test_read_only_hint_does_not_lower_the_effect_and_default_is_write`, `tests/fleet/test_external_servers.py::test_external_names_cannot_shadow_connector_or_arbora_names` | Rule: an external server serves under least authority. | Each refusal of the row leaves the record and the connection unchanged. |
| PT-234 | ARBORA-FLEET-R101.7 | `tests/fleet/test_external_servers.py::test_descriptions_and_results_are_marked_untrusted`, `tests/fleet/test_external_attended.py::test_an_external_prompt_keeps_no_field_a_system_prompt_is_composed_from` | Behavior: external text is marked untrusted. | Each refusal of the row leaves the record and the connection unchanged. |
| PT-235 | ARBORA-FLEET-R101.8 | `tests/fleet/test_external_servers.py::test_stdio_external_sees_only_its_declared_environment` | Rule: a stdio external server sees only its declared environment. | Each refusal of the row leaves the record and the connection unchanged. |
| PT-236 | ARBORA-FLEET-R101.9 | `tests/fleet/test_external_servers.py::test_pending_row_names_the_reason_and_the_exact_admit_call` | Behavior: fleet.servers reports class, reason and the admit call. | Each refusal of the row leaves the record and the connection unchanged. |
| PT-237 | ARBORA-FLEET-R101.10 | `tests/fleet/test_external_servers.py::test_unknown_server_is_registered_used_updated_and_removed_without_restart`, `tests/fleet/test_external_attended.py::test_the_live_probe_of_a_run_time_registered_server_is_served_before_any_child_starts`, `tests/fleet/test_external_servers.py::test_a_connector_registered_at_run_time_is_never_admitted_as_external` | Behavior: servers change at run time through a served operation. | Each refusal of the row leaves the record and the connection unchanged. |
| PT-238 | ARBORA-FLEET-R101.11 | `tests/fleet/test_external_servers.py::test_seed_never_undoes_a_run_time_change_or_resurrects_a_removal`, `tests/fleet/test_external_servers.py::test_a_standard_mcp_servers_entry_needs_no_extra_key_and_is_pending`, `tests/fleet/test_external_servers.py::test_the_allowed_private_host_belongs_to_one_registration`, `tests/fleet/test_external_attended.py::test_a_literal_secret_in_the_seed_is_reported_by_name_never_by_value` | Rule: the file only seeds the registry. | Each refusal of the row leaves the record and the connection unchanged. |
| PT-239 | ARBORA-FLEET-R101.12 | `tests/fleet/test_external_servers.py::test_the_server_operations_are_served_through_the_bound_registry` | Wiring: the registry and operations are bound at boot. | Each refusal of the row leaves the record and the connection unchanged. |
| PT-240 | ARBORA-FLEET-R101.13 | `tests/fleet/test_external_servers.py::test_both_classes_side_by_side_through_one_door`, `tests/fleet/test_external_servers.py::test_an_unauthenticated_caller_is_refused_at_the_door_for_an_auth_none_server`, `tests/fleet/test_external_evidence.py::test_stale_evidence_refuses_the_connector_by_code_and_never_makes_it_external`, `tests/test_real_boot_external.py::test_an_unknown_unauthenticated_server_is_registered_used_and_removed_for_good` | Hot-path proof: both classes side by side. | Each refusal of the row leaves the record and the connection unchanged. |
| PT-248 | ARBORA-FLEET-R101.14 | `tests/fleet/test_external_sandbox.py::test_an_external_stdio_server_cannot_read_outside_its_sandbox` | Planned: an external stdio server runs in the sandbox. | A refused launch starts no process. |
| PT-249 | ARBORA-FLEET-R101.15 | `tests/fleet/test_server_registry_record.py::test_the_registry_uses_the_typed_record` | Planned: the registry record is a typed engine record. | A refused write leaves the record unchanged. |
| PT-250 | ARBORA-FLEET-R101.16 | `tests/fleet/test_server_registry_record.py::test_remove_deletes_the_record_and_keeps_its_events` | Planned: removal deletes the record through DeregisterServer. | A refused removal leaves the record unchanged. |
| PT-291 | ARBORA-FLEET-R101.17 | `tests/fleet/test_external_servers.py::test_the_manifest_makes_a_connector_only_for_the_same_package`, `tests/fleet/test_external_servers.py::test_a_later_manifest_repairs_what_only_the_seed_left_pending`, `tests/fleet/test_external_servers.py::test_a_later_manifest_never_touches_a_person_s_decision`, `tests/fleet/test_external_servers.py::test_a_pending_record_without_an_origin_stays_pending_and_listed`, `tests/fleet/test_external_servers.py::test_a_server_that_serves_another_package_is_refused` | A connector of the manifest is onboarded, and every other server stays pending. | A record of a person or of unknown origin does not change. |
| PT-9180 | ARBORA-FLEET-R101.21 | `tests/fleet/test_service_addresses.py::test_a_server_that_asks_for_the_login_names_the_setting`, `tests/fleet/test_service_addresses.py::test_a_connector_registered_through_an_operation_gets_no_credential`, `tests/fleet/test_service_addresses.py::test_a_connector_moved_through_an_operation_gets_no_credential`, `tests/fleet/test_service_addresses.py::test_the_whole_address_counts`, `tests/fleet/test_service_addresses.py::test_the_same_address_in_another_spelling_is_served`, `tests/fleet/test_service_addresses.py::test_the_message_path_of_a_named_event_stream_is_served`, `tests/fleet/test_service_addresses.py::test_a_changed_file_counts_and_an_unreadable_one_names_nothing`, `tests/fleet/test_service_addresses.py::test_a_redirect_carries_no_credential_to_another_address`, `tests/fleet/test_service_addresses.py::test_the_server_row_says_why_no_credential_is_sent`, `tests/fleet/test_service_addresses.py::test_a_process_without_a_rule_sends_no_credential`, `tests/fleet/test_service_addresses.py::test_the_rule_of_the_start_holds_before_the_registry_is_there`, `tests/fleet/test_service_addresses.py::test_a_one_shot_process_uses_the_addresses_of_its_launch`, `tests/fleet/test_service_addresses.py::test_no_code_sends_the_service_credential_past_the_check` | A named address and the message path of a named event stream get the credential in each mode. | An address that an operation registered or changed, another scheme, port, host or path, and a redirect get none. |
| PT-9181 | ARBORA-FLEET-R101.22 | `tests/fleet/test_registration_approval.py::test_a_command_of_a_non_administrator_waits_for_an_approval` | Planned: an administrator registers a command without an approval. | A registration of another caller starts no process before the approval. |
| PT-9182 | ARBORA-FLEET-R101.23 | `tests/fleet/test_connector_audience.py::test_a_token_of_one_connector_opens_no_other` | Planned: each connector accepts its own token. | A token of another connector gets 401. |
| PT-9183 | ARBORA-FLEET-R101.24 | `tests/fleet/test_encrypted_connectors.py::test_an_unencrypted_address_gets_no_login` | Planned: a connector with a certificate of the cluster is served. | An unencrypted address without the setting gets no login. |
| PT-9184 | ARBORA-FLEET-R101.25 | `tests/fleet/test_declared_references.py::test_an_undeclared_reference_is_refused_and_nothing_is_sent`, `tests/fleet/test_declared_references.py::test_a_reference_declared_for_another_address_is_refused`, `tests/fleet/test_declared_references.py::test_the_first_look_at_a_pending_server_carries_no_header`, `tests/fleet/test_declared_references.py::test_an_approved_server_gets_its_declared_header`, `tests/fleet/test_declared_references.py::test_a_changed_address_takes_no_header_along`, `tests/fleet/test_declared_references.py::test_a_stored_entry_from_before_the_rule_sends_no_secret`, `tests/fleet/test_declared_references.py::test_a_secret_of_arbora_is_refused_even_when_the_file_names_it`, `tests/fleet/test_declared_references.py::test_a_copy_of_an_own_secret_under_another_name_is_not_sent`, `tests/fleet/test_declared_references.py::test_a_login_provider_is_taken_only_from_the_deployment`, `tests/fleet/test_declared_references.py::test_every_expanded_field_follows_the_rule`, `tests/fleet/test_declared_references.py::test_every_secret_setting_is_an_own_secret_or_one_of_a_service`, `tests/fleet/test_declared_references.py::test_no_file_operation_changes_the_deployments_configuration`, `tests/fleet/test_declared_references.py::test_no_registration_tool_writes_the_deployments_configuration` | An approved server gets the header that the fleet file gives to its address. | An undeclared reference, another address, a stored entry without a declaration, a pending server and a secret of arbora itself get nothing. |
- `ARBORA-FLEET-R102`: `tests/mcp_server/test_door_lists_connector_content.py::test_standard_lists_include_admitted_connector_prompts_and_resources` (the standard lists include each admitted connector's prompts, skills and resources under their fleet names, and a hidden connector leaves them)
- `ARBORA-FLEET-R130`: `tests/mcp_server/test_arbora_manifest_matches_client.py::test_every_manifest_action_is_a_client_method` (L2): each manifest action is a method of the installed client.
- `ARBORA-FLEET-R131`: `tests/fleet/test_city_coverage_classes_live.py::test_every_anchor_is_a_live_class` (L2): every anchor is a class of the installed ontology.
- `ARBORA-FLEET-R132`: `tests/fleet/test_deployed_surface_receipt.py::test_the_served_composition_reads_the_engine_receipt` (L2): the receipt is the client's own `McpCatalogReconciliationReceipt`.
- `ARBORA-FLEET-R133`: `tests/pin_lag/test_question_kind_wire.py::test_every_kind_arbora_sends_is_in_the_engine_snake_case_set`, `tests/api/test_operator_audit_served.py::test_the_port_writes_and_reads_the_engine_operator_chain` and `tests/a2a/test_agent_run_delegation_served.py::test_a_first_run_records_one_agent_run_delegation` (L2): the three invariants hold on the installed engine.
- `ARBORA-FLEET-R134`: `tests/test_pin_lag_markers_match_guards.py::test_a_marker_names_a_live_guard` (L2, planned): a marker names a live guard.
| PT-221 | ARBORA-FLEET-R099.1 | `tests/test_usecase_prompts.py::test_a_use_case_is_a_prompt_carrying_its_whole_run` | A listed question arrives as a runnable prompt named `usecase/<question-id>` with title, tags and the `_meta` fields under `team.knuckles/usecase`. | An unknown question refuses USECASE_UNKNOWN. |
| PT-222 | ARBORA-FLEET-R099.2 | `tests/test_usecase_prompts.py::test_native_cases_are_served_from_first_start_and_planned_never` | A fresh install with no connector onboarded lists every native question of the bundled catalogue. | No native question is missing from the first listing. |
| PT-223 | ARBORA-FLEET-R099.3 | `tests/test_usecase_prompts.py::test_onboarding_adds_removal_withdraws_and_next_release_follows_versions` | Onboarding a connector lists the questions it completes; each change sends the prompts list-changed notification. | Removing a connector withdraws the questions that need it. |
| PT-224 | ARBORA-FLEET-R099.4 | `tests/test_usecase_prompts.py::test_every_agent_has_a_use_case_and_every_use_case_names_existing_agents` | Every prompt under `arbora/prompts/` is named by at least one catalogue question from first start. | A prompt without a question fails the test. |
| PT-225 | ARBORA-FLEET-R099.5 | `tests/test_usecase_prompts.py::test_the_catalogue_is_one_pinned_versioned_schema_and_the_old_form_is_gone` | The build bundles the pinned catalogue and the package carries it. | A catalogue failing the schema validation fails the build with CATALOGUE_INVALID. |
| PT-226 | ARBORA-FLEET-R100 | `tests/test_usecase_prompts.py::test_one_whole_run_over_a_fixture_fleet_with_parallel_steps_and_an_approval` | The run is admitted by priority and its hops run in dependency order with parallel stages. | Dependent hops wait only for what they need. |
| PT-226a | ARBORA-FLEET-R127 | `tests/test_usecase_prompts.py::test_onboarding_adds_removal_withdraws_and_next_release_follows_versions` | A planned case is never served; a next-release case is served only when the running versions satisfy its minimums; each change notifies | |
| PT-226b | ARBORA-FLEET-R128 | `tests/test_usecase_prompts.py::test_every_agent_has_a_use_case_and_every_use_case_names_existing_agents` | An agent with no case and a case naming a missing arbora agent each fail the build | |

## Row test entries

- `ARBORA-FLEET-R099.1`: `tests/test_usecase_prompts.py::test_a_use_case_is_a_prompt_carrying_its_whole_run`: a listed question arrives as a runnable prompt named `usecase/<question-id>` with title, tags and the `_meta` fields under `team.knuckles/usecase`; an unknown question refuses USECASE_UNKNOWN.
- `ARBORA-FLEET-R099.2`: `tests/test_usecase_prompts.py::test_native_cases_are_served_from_first_start_and_planned_never`: a fresh install with no connector onboarded lists every native question of the bundled catalogue.
- `ARBORA-FLEET-R099.3`: `tests/test_usecase_prompts.py::test_onboarding_adds_removal_withdraws_and_next_release_follows_versions`: onboarding a connector lists the questions it completes, removing one withdraws them, and each change sends the prompts list-changed notification.
- `ARBORA-FLEET-R099.4`: `tests/test_usecase_prompts.py::test_every_agent_has_a_use_case_and_every_use_case_names_existing_agents`: every prompt under `arbora/prompts/` is named by at least one catalogue question from first start.
- `ARBORA-FLEET-R099.5`: `tests/test_usecase_prompts.py::test_the_catalogue_is_one_pinned_versioned_schema_and_the_old_form_is_gone`: the build bundles the pinned catalogue and a catalogue failing the schema validation fails the build.
- `ARBORA-FLEET-R100`: `tests/test_usecase_prompts.py::test_one_whole_run_over_a_fixture_fleet_with_parallel_steps_and_an_approval`: the run is admitted by priority and its hops run in dependency order with parallel stages.
- `ARBORA-FLEET-R127`: `tests/test_usecase_prompts.py::test_onboarding_adds_removal_withdraws_and_next_release_follows_versions`: the served set is exactly the runnable set, and each change notifies.
- `ARBORA-FLEET-R128`: `tests/test_usecase_prompts.py::test_every_agent_has_a_use_case_and_every_use_case_names_existing_agents`: no agent without a case and no case without its agent.

| PT-241 | ARBORA-FLEET-R121 | `tests/core/test_capability_binding.py`, `tests/api/test_research_web_backends.py`, `tests/inventory/test_probes.py::test_missing_capability_refuses_typed_before_any_call`, `tests/messaging/test_alert_operation.py`, `tests/mcp_server/test_legacy_action_parity.py::test_a_capability_mapped_action_binds_its_provider_or_refuses_typed` |
| PT-242 | ARBORA-FLEET-R122 | `tests/gateway/test_config.py::test_a_connector_without_an_admitted_card_has_no_widget`, `tests/identity/test_resource_protocol_access.py::test_enforcement_is_declared_by_an_admitted_connector_never_by_name` |
| PT-243 | ARBORA-FLEET-R123 | `tests/fleet/test_connector_lifecycle_served.py::test_an_unknown_connector_lives_its_whole_life_beside_a_second_one`, `::test_a_declaration_is_not_served_before_the_engine_admits_the_release` |
| PT-244 | ARBORA-FLEET-R124 | `tests/test_check_connector_names.py::test_a_planted_name_fails_and_the_name_comes_from_the_registry`, `::test_docstrings_and_longer_tokens_are_not_findings`, `::test_a_missing_registry_cannot_run_and_never_passes_in_ci`, `::test_a_registered_repository_name_forbids_its_served_forms`, `::test_the_listing_holds_every_module_on_disk_and_no_cache` |
| PT-245 | ARBORA-FLEET-R125 | `tests/fleet/test_connector_lifecycle_served.py::test_an_unknown_connector_lives_its_whole_life_beside_a_second_one` |
| PT-295 | ARBORA-FLEET-R027.11 | `tests/mcp_server/test_catalog_warmup.py::test_a_receipt_past_its_age_is_renewed_before_the_onboarding`, `tests/mcp_server/test_catalog_warmup.py::test_an_invalid_receipt_is_never_renewed`, `tests/fleet/test_stale_receipt_renewal.py::test_only_unchanged_own_content_renews_the_receipt_at_start` | The receipt is renewed once, then the catalog is published. | An invalid receipt or changed content renews nothing. |
| PT-296 | ARBORA-FLEET-R101.18 | `tests/fleet/test_external_servers.py::test_a_second_start_keeps_every_class_and_writes_nothing`, `tests/fleet/test_external_servers.py::test_a_failed_read_keeps_the_last_state_and_names_the_fault`, `tests/fleet/test_external_servers.py::test_a_manifest_that_arrives_late_repairs_the_running_process`, `tests/fleet/test_subsystem_health.py::test_a_registry_fault_degrades_the_fleet_only` | Every class is unchanged after a restart, and a fault clears when its source is readable. | A server without a read record stays pending. |
| PT-9190 | ARBORA-FLEET-R103 | `tests/api/test_approval_scope.py::test_a_connector_with_an_identity_gets_a_proof_of_this_call`, `tests/api/test_approval_scope.py::test_a_connector_without_an_identity_gets_the_used_up_reference`, `tests/api/test_approval_scope.py::test_a_call_without_an_approval_carries_none` | A connector with an identity gets a proof of its call. | A call without an approval carries none. |
| PT-9191 | ARBORA-FLEET-R103.1 | `tests/fleet/test_approval_proof.py::test_a_connector_learns_who_approved_exactly_once`, `tests/fleet/test_approval_proof.py::test_only_one_of_many_parallel_redemptions_gets_a_yes`, `tests/fleet/test_approval_proof.py::test_a_changed_field_names_no_proof_and_uses_none_up`, `tests/fleet/test_approval_proof.py::test_another_connector_gets_the_same_refusal_as_for_an_unknown_proof`, `tests/fleet/test_approval_proof.py::test_a_record_that_arbora_did_not_write_is_no_proof`, `tests/fleet/test_approval_proof.py::test_a_changed_record_is_refused_and_stays_used_up`, `tests/fleet/test_approval_proof.py::test_the_mark_belongs_to_one_record_and_one_process`, `tests/fleet/test_approval_proof.py::test_a_plan_without_the_approval_of_a_person_gives_no_yes`, `tests/fleet/test_approval_proof.py::test_a_proof_ends_with_its_call`, `tests/fleet/test_approval_proof.py::test_a_call_that_ends_during_the_redemption_gets_no_yes`, `tests/fleet/test_approval_proof.py::test_a_restart_voids_every_open_proof`, `tests/fleet/test_approval_proof.py::test_a_proof_expires`, `tests/fleet/test_approval_proof.py::test_only_the_deployed_and_enabled_connector_gets_and_redeems_a_proof`, `tests/fleet/test_approval_proof.py::test_an_engine_that_does_not_answer_is_a_no` | One redemption gets the approver. | A changed, foreign, late or planted proof gets no answer. |
| PT-9192 | ARBORA-FLEET-R103.2 | `tests/api/test_approval_redeem_route.py::test_the_connector_of_the_call_gets_one_answer`, `tests/api/test_approval_redeem_route.py::test_a_refusal_says_nothing_about_another_approval`, `tests/api/test_approval_redeem_route.py::test_only_the_token_of_a_workload_opens_the_route`, `tests/api/test_approval_redeem_route.py::test_a_body_that_is_too_large_is_refused`, `tests/api/test_approval_redeem_route.py::test_a_redemption_in_parallel_with_the_end_of_the_call` | The connector of the call gets one answer. | Any other token gets 401, and a refusal says nothing about another approval. |
| PT-9193 | ARBORA-FLEET-R103.3 | `tests/deployment/test_helm_connector_approvals.py::test_a_connector_with_a_package_gets_an_account_and_a_short_token`, `tests/deployment/test_helm_connector_approvals.py::test_a_connector_without_a_package_gets_no_identity`, `tests/deployment/test_helm_connector_approvals.py::test_arbora_reads_the_identities_that_the_chart_writes`, `tests/deployment/test_helm_connector_approvals.py::test_nothing_changes_while_it_is_switched_off`, `tests/deployment/test_helm_connector_approvals.py::test_an_open_or_incomplete_declaration_does_not_render` | A connector with a package renders with its own account and token. | An incomplete or unencrypted declaration does not render. |
| PT-9194 | ARBORA-FLEET-R103.4 | `tests/api/test_group_approval.py::test_parallel_calls_never_pass_the_count` | Planned: as many calls run as the person approved. | A call above the count is refused. |
| PT-299 | ARBORA-FLEET-R041.23 | `tests/fleet/test_fleet_onboarding.py::test_a_registered_connector_is_onboarded_until_the_engine_holds_it`, `tests/fleet/test_external_servers.py::test_a_repeated_bind_mounts_only_what_changed` | The first pass onboards a connector that only the registry names. | A mounted server alone never counts as admitted. |
| PT-297 | ARBORA-FLEET-R002.10 | `tests/fleet/test_definitions_from_sdk_pack.py::test_an_entry_without_a_version_takes_the_version_of_its_release`, `tests/fleet/test_versioned_definitions_served.py::test_a_new_release_asks_only_about_changed_entries` | Unchanged entries are admitted without a question. | A breaking change is refused before the import. |
| PT-298 | ARBORA-FLEET-R041.16.1 | `tests/fleet/test_fleet_onboarding.py::test_a_pack_of_an_older_engine_is_imported_again` | The pass imports the pack. | Another engine refusal fails the connector. |
- `ARBORA-FLEET-R140.1`: `tests/fleet/test_computer_use_one_door.py::test_the_three_transports_reach_one_invoke_pipeline` (planned): each transport produces the same served result for the same computer-use call.
- `ARBORA-FLEET-R140.2`: `tests/fleet/test_computer_use_one_door.py::test_the_served_annotation_decides_the_effect_class` (planned): a read-only annotation never gates; a destructive annotation gates whatever its arguments carry.
- `ARBORA-FLEET-R140.3`: `tests/fleet/test_computer_use_one_door.py::test_target_changing_dispatch_waits_for_the_approval_lease` (planned): without the lease the call refuses before target contact; with the lease the call dispatches once.
- `ARBORA-FLEET-R140.4`: `tests/fleet/test_computer_use_one_door.py::test_connector_refusals_pass_through_unchanged` (planned): each fixture refusal reaches the caller with its code unchanged.
- `ARBORA-FLEET-R140.5`: `tests/fleet/test_computer_use_one_door.py::test_the_fleet_handler_is_the_one_attachment_point` (planned): the served surface exposes the computer-use call only through the `fleet.call` entry.
- `ARBORA-FLEET-R140.6`: `tests/fleet/test_computer_use_one_door.py::test_the_observation_path_adds_no_gate_and_no_preview` (planned): an observation call performs zero approval probes and one child transport hop.
- `ARBORA-FLEET-R140.7`: `tests/fleet/test_computer_use_phase_caps.py::test_the_phase_caps_hold` (planned): the p50 and p95 of each phase stay at or below the cap of `ARBORA-FLEET-R140.7`, and the test fails above it.

## Failure modes

| Row | Invalid input | Missing dependency | Concurrency or race | Partial failure | Retry and idempotency | Timeout or limit | Authz boundary | Upgrade, migration, rollback |
|---|---|---|---|---|---|---|---|---|
| `ARBORA-FLEET-R101.21` | ARBORA-FLEET-R101.21 (a URL without a host names no address) | ARBORA-FLEET-R101.21 (an unreadable fleet file names no address) | n/a: each request reads one version of the file | n/a: the row writes nothing | n/a: the check has no state | n/a: a local file read | ARBORA-FLEET-R101.21 (an operation cannot direct the credential) | ARBORA-FLEET-R101.21 (a connector whose registered address differs from the fleet file gets no credential after the upgrade, and its server row says so) |
| `ARBORA-FLEET-R101.22` | ARBORA-FLEET-R101.22 (a malformed command is refused before the plan) | ARBORA-FLEET-R101.22 (no approval check, no start) | ARBORA-FLEET-R101.22 (a changed command voids the approval) | n/a: a refused plan writes nothing | ARBORA-FLEET-R101.22 (an approval is spent once) | ARBORA-FLEET-R101.22 (an approval ends with its plan) | ARBORA-FLEET-R101.22 (only an administrator approves) | n/a: existing registrations stay as they are |
| `ARBORA-FLEET-R101.23` | ARBORA-FLEET-R101.23 (a registration without an audience gets no login) | ARBORA-FLEET-R101.23 (an issuer without the audience refuses) | n/a: one token for each audience | n/a: the row writes nothing | n/a: a new token is asked for | ARBORA-FLEET-R101.23 (the token ends with its lifetime) | ARBORA-FLEET-R101.23 (one connector cannot use the token of another) | ARBORA-FLEET-R101.23 (connectors must accept their own audience first) |
| `ARBORA-FLEET-R101.24` | ARBORA-FLEET-R101.24 (an address without a scheme names no server) | ARBORA-FLEET-R101.24 (a certificate that does not verify ends the connection) | n/a: each connection is checked alone | n/a: the row writes nothing | n/a: a refused connection sends nothing | ARBORA-FLEET-R101.24 (a certificate that ended is refused) | ARBORA-FLEET-R101.24 (only the workload with the certificate of the name is reached) | ARBORA-FLEET-R101.24 (each connector needs a certificate before the setting is removed) |
| `ARBORA-FLEET-R101.25` | ARBORA-FLEET-R101.25 (a declaration without a target matches no entry) | ARBORA-FLEET-R101.25 (an unreadable fleet file gives no secret) | n/a: each connection reads one version of the file | n/a: a refused registration writes nothing | n/a: the check has no state | n/a: a local file read | ARBORA-FLEET-R101.25 (an operation cannot direct a secret) | ARBORA-FLEET-R101.25 (a stored entry that the fleet file does not cover is refused after the upgrade, and the error names the file) |
| `ARBORA-FLEET-R002.3` | ARBORA-FLEET-R002.3 (an entry that declares no version or carries an unknown required field is refused). | ARBORA-FLEET-R002.1 (the pack is captured before it is read). | n/a: one pack is read once. | n/a: every definition is parsed before any is admitted. | n/a: a read of the same pack gives the same definitions. | n/a: the reader reads no clock. | n/a: the reader decides no authority. | ARBORA-FLEET-R002.3 (the reader takes the SDK's published shape only). |
| `ARBORA-FLEET-R002.4` | ARBORA-FLEET-R002.4 (an equal version with another digest is refused) | ARBORA-FLEET-R002.4 (no answer of the engine is refused) | ARBORA-FLEET-R002.4 (the generation is swapped in one step) | ARBORA-FLEET-R002.4 (a refusal leaves the prior generation whole) | ARBORA-FLEET-R002.4 (the same definition again changes nothing) | n/a: one engine answer per definition | n/a: the pass runs under the host session | ARBORA-FLEET-R002.4 (a major version needs a migration id and a new admission) |
| `ARBORA-FLEET-R041.17.1` | ARBORA-FLEET-R041.17.1 (a data resource names one class and a mapped field one property, so the engine's shapes accept the batch). | ARBORA-FLEET-R041.17 (the asset set it extends). | n/a: one pass writes one batch. | ARBORA-FLEET-R041.17.1 (a refused write fails the connector, and the next pass writes the whole set). | ARBORA-FLEET-R041.17.1 (the same batch adds the same triples). | n/a: the call carries the engine client timeout. | ARBORA-FLEET-R041.17.1 (the write runs as the verified process session). | n/a: no stored shape changes. |
| `ARBORA-FLEET-R041.17.2` | ARBORA-FLEET-R041.17.2 (a write that a shape refuses ends the pass with the engine's code) | ARBORA-FLEET-R041.17 (the write that it judges) | n/a: one pass writes one batch | ARBORA-FLEET-R041.17.2 (a refused batch leaves the connector refused, and the next pass sends the whole set) | ARBORA-FLEET-R041.17 (the same batch adds the same triples) | n/a: the call carries the engine client timeout | ARBORA-FLEET-R041.17 (the write runs as the verified process session) | n/a: no stored shape changes |
| `ARBORA-FLEET-R041.17.3` | ARBORA-FLEET-R041.17.3 (a source without one class is no data resource and is named) | ARBORA-FLEET-R041.17 (the asset set that it completes) | n/a: a pure read of one pack | n/a: a pure read of one pack | n/a: the same pack gives the same classes | n/a: the pack is already size-bounded | n/a: it reads no secret and makes no decision | n/a: no stored shape changes |
| `ARBORA-FLEET-R027.10` | n/a: the pass takes no caller input. | ARBORA-FLEET-R027.10 (an engine without the attest op refuses and the pass reports it). | ARBORA-FLEET-R027.10 (the idempotency key names the stale receipt, so a concurrent pass replays the same attest). | n/a: one attest. | ARBORA-FLEET-R027.10 (a replay of the same stale receipt issues no second receipt). | n/a: the call carries the engine client timeout. | ARBORA-FLEET-R027.10 (the engine refuses ACCESS_DENIED without the pack-control grant). | n/a: no stored shape changes. |
| `ARBORA-FLEET-R027.11` | ARBORA-FLEET-R027.11 (an invalid receipt is refused and never renewed) | ARBORA-FLEET-R027.10 (the renewal that it reuses) | n/a: one warm-up thread renews before the onboarding starts | n/a: a failed renewal leaves the old receipt, and the warm-up tries again | ARBORA-FLEET-R027.10 (a replay of the same attest issues no receipt) | n/a: the warm-up waits longer after each failure | ARBORA-FLEET-R027.10 (the attest runs as the verified process session) | n/a: no stored shape changes |
| `ARBORA-FLEET-R029.2` | ARBORA-FLEET-R029.2 (a table member without packaged authority fails the candidate build) | ARBORA-FLEET-R029 | n/a: the table is built once per server | n/a: candidates are built whole or the dispatch fails | n/a: building is a pure read | n/a: the build has no deadline of its own | ARBORA-FLEET-R029.2 (the table holds exactly the ToolSpec families) | n/a: no migration; the table is derived at build time |
| `ARBORA-FLEET-R099.1` | `ARBORA-FLEET-R099.1` (an unknown question id refuses USECASE_UNKNOWN) | `ARBORA-FLEET-R099.5` (the bundled catalogue the prompt reads) | n/a: the listing reads immutable package data | n/a: one question serves one prompt; nothing is written | n/a: a prompt get is a pure read of the bundle | n/a: no new limit; the served read carries the one door deadline | `ARBORA-FLEET-R019` (the listing chokepoint still applies) | `ARBORA-FLEET-R099.5` (a catalogue pin moves with the build; no stored state migrates) |
| `ARBORA-FLEET-R099.2` | `ARBORA-FLEET-R099.1` (a malformed question never reaches the listing) | n/a: a native question names no connector, so no admission is missing | n/a: the first listing reads immutable package data | n/a: the listing answers whole; no question is listed half-way | n/a: a repeat list returns the same native set | n/a: no new limit; the served read carries the one door deadline | `ARBORA-FLEET-R019` (the listing chokepoint still applies) | `ARBORA-FLEET-R099.5` (a new bundle changes the native set at the next build) |
| `ARBORA-FLEET-R099.3` | `ARBORA-FLEET-R099.3` (a question naming an unknown connector stays withdrawn) | `ARBORA-FLEET-R041` (the onboarding pass admits the connector; without it the question stays withdrawn) | n/a: the filter reads the admitted set as one snapshot per list call | n/a: a removal withdraws the dependent questions whole | n/a: replaying an admission change recomputes the same listed set | n/a: no new limit on the listing | `ARBORA-FLEET-R019` (the listing chokepoint still applies) | n/a: no stored question state; the admitted set decides |
| `ARBORA-FLEET-R099.4` | `ARBORA-FLEET-R099.4` (a prompt without a question fails the bound test) | `ARBORA-FLEET-R044.4` (arbora's own prompts are served from `arbora/prompts/`) | n/a: the agent set is committed prompt files | n/a: coverage is whole-set; the test names every prompt | n/a: rerunning the check reads the same files | n/a: no new limit | `ARBORA-FLEET-R019` (the served prompts pass the listing chokepoint) | n/a: adding a prompt is an ordinary content commit |
| `ARBORA-FLEET-R099.5` | `ARBORA-FLEET-R099.5` (a catalogue failing the schema validation fails the build) | n/a: the pinned published source is the only input | n/a: one build runs one fetch | `ARBORA-FLEET-R099.5` (a failed fetch or validation fails the build; no package is cut half-bundled) | n/a: a rerun refetches the same pinned version | n/a: the build's own budget bounds the fetch | n/a: the fetch reads a published source with no credential | `ARBORA-FLEET-R099.5` (a pin move changes the bundle; an older wheel keeps its own) |
| `ARBORA-FLEET-R040.4` | `ARBORA-FLEET-R040.4` (a task naming an unadmitted connector never reaches composition) | `ARBORA-FLEET-R040` (the served prompt the run reads) | n/a: the prompt document is immutable package data per run | `ARBORA-FLEET-R040.3` (a prompt-less connector reports surface_gap; the run is never half-composed) | n/a: a repeat delegation composes the same prompt bytes | n/a: no new limit; the prompt read rides the served relay | `ARBORA-FLEET-R040.1` (the served door gates the prompt read) | n/a: the prompt document version rides the connector pack cut |
| `ARBORA-FLEET-R041.22` | `ARBORA-FLEET-R041` (a malformed built pack refuses at the onboarding validation) | `ARBORA-FLEET-R040` (the served surfaces an admitted connector must carry) | n/a: admission is one ordered pass per connector | `ARBORA-FLEET-R041.4` (an unapproved offer is marked with a typed cause; none of its tools is admitted) | n/a: a re-offered pack re-runs the same admission pass | `ARBORA-FLEET-R041.12` (the pack capture stays under the connector rate limit) | `ARBORA-FLEET-R041.4` (the recorded human approval is the authz boundary) | `ARBORA-FLEET-R041.14` (onboarding follows discovery and list changes; a rebuilt connector re-admits) |
| `ARBORA-FLEET-R041.23` | n/a: the row takes no input | ARBORA-FLEET-R101.18 | n/a: one onboarding thread runs the passes | ARBORA-FLEET-R041.4 (a failed connector stays unadmitted and the next pass captures it again) | ARBORA-FLEET-R041.23 (a second pass captures nothing that the engine admitted) | n/a: the capture has its own deadline | n/a: the import keeps its own admission | n/a: no stored record |
| `ARBORA-FLEET-R101.1` | ARBORA-FLEET-R101.1 (a malformed registration or call is refused with a typed code) | ARBORA-FLEET-R101.12 | n/a: each write is one compare-and-set on the record revision | n/a: a refused write leaves the record unchanged | n/a: a repeated call finds the moved revision and refuses | n/a: the probe has the multiplexer's own deadline | ARBORA-FLEET-R101.5 (no arbora credential reaches a non-connector) | n/a: the record is a generic engine node and needs no migration |
| `ARBORA-FLEET-R101.2` | ARBORA-FLEET-R101.2 (a malformed registration or call is refused with a typed code) | ARBORA-FLEET-R101.12 | n/a: each write is one compare-and-set on the record revision | n/a: a refused write leaves the record unchanged | n/a: a repeated call finds the moved revision and refuses | n/a: the probe has the multiplexer's own deadline | ARBORA-FLEET-R101.5 (no arbora credential reaches a non-connector) | n/a: the record is a generic engine node and needs no migration |
| `ARBORA-FLEET-R101.3` | ARBORA-FLEET-R101.3 (a malformed registration or call is refused with a typed code) | ARBORA-FLEET-R101.12 | n/a: each write is one compare-and-set on the record revision | n/a: a refused write leaves the record unchanged | n/a: a repeated call finds the moved revision and refuses | n/a: the probe has the multiplexer's own deadline | ARBORA-FLEET-R101.5 (no arbora credential reaches a non-connector) | n/a: the record is a generic engine node and needs no migration |
| `ARBORA-FLEET-R101.4` | ARBORA-FLEET-R101.4 (a malformed registration or call is refused with a typed code) | ARBORA-FLEET-R101.12 | n/a: each write is one compare-and-set on the record revision | n/a: a refused write leaves the record unchanged | n/a: a repeated call finds the moved revision and refuses | n/a: the probe has the multiplexer's own deadline | ARBORA-FLEET-R101.5 (no arbora credential reaches a non-connector) | n/a: the record is a generic engine node and needs no migration |
| `ARBORA-FLEET-R101.5` | ARBORA-FLEET-R101.5 (a malformed registration or call is refused with a typed code) | ARBORA-FLEET-R101.12 | n/a: each write is one compare-and-set on the record revision | n/a: a refused write leaves the record unchanged | n/a: a repeated call finds the moved revision and refuses | n/a: the probe has the multiplexer's own deadline | ARBORA-FLEET-R101.5 (no arbora credential reaches a non-connector) | n/a: the record is a generic engine node and needs no migration |
| `ARBORA-FLEET-R101.6` | ARBORA-FLEET-R101.6 (a malformed registration or call is refused with a typed code) | ARBORA-FLEET-R101.12 | n/a: each write is one compare-and-set on the record revision | n/a: a refused write leaves the record unchanged | n/a: a repeated call finds the moved revision and refuses | n/a: the probe has the multiplexer's own deadline | ARBORA-FLEET-R101.5 (no arbora credential reaches a non-connector) | n/a: the record is a generic engine node and needs no migration |
| `ARBORA-FLEET-R101.7` | ARBORA-FLEET-R101.7 (a malformed registration or call is refused with a typed code) | ARBORA-FLEET-R101.12 | n/a: each write is one compare-and-set on the record revision | n/a: a refused write leaves the record unchanged | n/a: a repeated call finds the moved revision and refuses | n/a: the probe has the multiplexer's own deadline | ARBORA-FLEET-R101.5 (no arbora credential reaches a non-connector) | n/a: the record is a generic engine node and needs no migration |
| `ARBORA-FLEET-R101.8` | ARBORA-FLEET-R101.8 (a malformed registration or call is refused with a typed code) | ARBORA-FLEET-R101.12 | n/a: each write is one compare-and-set on the record revision | n/a: a refused write leaves the record unchanged | n/a: a repeated call finds the moved revision and refuses | n/a: the probe has the multiplexer's own deadline | ARBORA-FLEET-R101.5 (no arbora credential reaches a non-connector) | n/a: the record is a generic engine node and needs no migration |
| `ARBORA-FLEET-R101.9` | ARBORA-FLEET-R101.9 (a malformed registration or call is refused with a typed code) | ARBORA-FLEET-R101.12 | n/a: each write is one compare-and-set on the record revision | n/a: a refused write leaves the record unchanged | n/a: a repeated call finds the moved revision and refuses | n/a: the probe has the multiplexer's own deadline | ARBORA-FLEET-R101.5 (no arbora credential reaches a non-connector) | n/a: the record is a generic engine node and needs no migration |
| `ARBORA-FLEET-R101.10` | ARBORA-FLEET-R101.10 (a malformed registration or call is refused with a typed code) | ARBORA-FLEET-R101.12 | n/a: each write is one compare-and-set on the record revision | n/a: a refused write leaves the record unchanged | n/a: a repeated call finds the moved revision and refuses | n/a: the probe has the multiplexer's own deadline | ARBORA-FLEET-R101.5 (no arbora credential reaches a non-connector) | n/a: the record is a generic engine node and needs no migration |
| `ARBORA-FLEET-R101.11` | ARBORA-FLEET-R101.11 (a malformed registration or call is refused with a typed code) | ARBORA-FLEET-R101.12 | n/a: each write is one compare-and-set on the record revision | n/a: a refused write leaves the record unchanged | n/a: a repeated call finds the moved revision and refuses | n/a: the probe has the multiplexer's own deadline | ARBORA-FLEET-R101.5 (no arbora credential reaches a non-connector) | n/a: the record is a generic engine node and needs no migration |
| `ARBORA-FLEET-R101.12` | ARBORA-FLEET-R101.12 (a malformed registration or call is refused with a typed code) | ARBORA-FLEET-R101.12 | n/a: each write is one compare-and-set on the record revision | n/a: a refused write leaves the record unchanged | n/a: a repeated call finds the moved revision and refuses | n/a: the probe has the multiplexer's own deadline | ARBORA-FLEET-R101.5 (no arbora credential reaches a non-connector) | n/a: the record is a generic engine node and needs no migration |
| `ARBORA-FLEET-R101.13` | ARBORA-FLEET-R101.13 (a malformed registration or call is refused with a typed code) | ARBORA-FLEET-R101.12 | n/a: each write is one compare-and-set on the record revision | n/a: a refused write leaves the record unchanged | n/a: a repeated call finds the moved revision and refuses | n/a: the probe has the multiplexer's own deadline | ARBORA-FLEET-R101.5 (no arbora credential reaches a non-connector) | n/a: the record is a generic engine node and needs no migration |
| `ARBORA-FLEET-R101.14` | ARBORA-FLEET-R101.14 (a malformed registration or call is refused with a typed code) | ARBORA-FLEET-R101.12 | n/a: each write is one compare-and-set on the record revision | n/a: a refused write leaves the record unchanged | n/a: a repeated call finds the moved revision and refuses | n/a: the probe has the multiplexer's own deadline | ARBORA-FLEET-R101.5 (no arbora credential reaches a non-connector) | n/a: the record is a generic engine node and needs no migration |
| `ARBORA-FLEET-R101.15` | ARBORA-FLEET-R101.15 (a malformed registration or call is refused with a typed code) | ARBORA-FLEET-R101.12 | n/a: each write is one compare-and-set on the record revision | n/a: a refused write leaves the record unchanged | n/a: a repeated call finds the moved revision and refuses | n/a: the probe has the multiplexer's own deadline | ARBORA-FLEET-R101.5 (no arbora credential reaches a non-connector) | n/a: the record is a generic engine node and needs no migration |
| `ARBORA-FLEET-R101.16` | ARBORA-FLEET-R101.16 (a malformed registration or call is refused with a typed code) | ARBORA-FLEET-R101.12 | n/a: each write is one compare-and-set on the record revision | n/a: a refused write leaves the record unchanged | n/a: a repeated call finds the moved revision and refuses | n/a: the probe has the multiplexer's own deadline | ARBORA-FLEET-R101.5 (no arbora credential reaches a non-connector) | n/a: the record is a generic engine node and needs no migration |
| `ARBORA-FLEET-R101.17` | ARBORA-FLEET-R101.17 (a malformed registration or call is refused with a typed code) | ARBORA-FLEET-R101.12 | n/a: each write is one compare-and-set on the record revision | n/a: a refused write leaves the record unchanged | n/a: a repeated call finds the moved revision and refuses | n/a: the probe has the multiplexer's own deadline | ARBORA-FLEET-R101.5 (no arbora credential reaches a non-connector) | n/a: the record is a generic engine node and needs no migration |
| `ARBORA-FLEET-R041.16.1` | ARBORA-FLEET-R041.16.1 (only the undecodable code is no head) | ARBORA-FLEET-R041.16.1 (any other refusal fails the pass) | n/a: one pass reads one connector | ARBORA-FLEET-R041.16.1 (a refused import keeps the old rows, and the next pass imports again) | ARBORA-FLEET-R041.16.1 (the read after the import has a head) | n/a: one read | n/a: the import keeps its own authority | ARBORA-FLEET-R041.16.1 (a store of an older engine recovers) |
| `ARBORA-FLEET-R002.10` | ARBORA-FLEET-R002.10 (an entry with no version and no verified release is refused) | ARBORA-FLEET-R002.4 (the engine decision on a changed entry) | n/a: one pass admits one pack | ARBORA-FLEET-R002.4 (a refusal leaves the prior generation whole) | ARBORA-FLEET-R002.10 (the same content is unchanged under every release) | n/a: the reader reads no clock | n/a: the reader decides no authority | ARBORA-FLEET-R002.10 (a rollback to an older release number is admitted) |
| `ARBORA-FLEET-R101.18` | ARBORA-FLEET-R101.18 (an unreadable fleet file or manifest is a named fault) | ARBORA-FLEET-R101.12 | n/a: one onboarding thread binds the registry | ARBORA-FLEET-R101.18 (a seed that stops leaves the records that it wrote, and the next bind completes them) | ARBORA-FLEET-R101.18 (a second start writes nothing) | ARBORA-FLEET-R101.18 (a faulted registry is read again each minute) | ARBORA-FLEET-R101.18 (public health names the source only, never the cause) | ARBORA-FLEET-R101.17 |
| `ARBORA-FLEET-R096` | ARBORA-FLEET-R096 (a refused input leaves the record unchanged) | n/a: no new dependency | n/a: each read is one probe | n/a: a refused launch changes nothing | n/a: the next pass retries with bounded backoff | n/a: the probe has the multiplexer's own deadline | ARBORA-FLEET-R101.5 (an unadmitted server gets no arbora credential) | n/a: no migration |
| `ARBORA-FLEET-R102` | n/a: the lists take no parameters beyond the cursor | `ARBORA-FLEET-R040.3` (the catalog snapshot the lists read) | n/a: a list is one snapshot read | n/a: a connector that fails its probe is absent and counted as a surface gap, never a partial item | n/a: a repeat list reads the same snapshot | `ARBORA-FLEET-R040.1` (the relay bounds apply) | `ARBORA-FLEET-R040.1` (hidden or unimported items answer NOT_FOUND and are not listed) | n/a: the lists are additive; clients that ignore connector items see the earlier lists |
| `ARBORA-FLEET-R100` | `ARBORA-FLEET-R100` (a cycle or an unknown dependency refuses before any step runs) | n/a: the run is the served plan operation, whose own admission applies | `ARBORA-FLEET-R100` (independent steps run at once; the bound test makes two steps wait for each other and passes only when both run together) | n/a: a failed step leaves its dependents unstarted, by the plan operation | n/a: each step runs once per request key | n/a: the plan carries the served operation's own bounds | `ARBORA-FLEET-R100` (a change is an approval handoff arbora previews; nothing that changes is a plan task) | n/a: a run is transient; no state migrates |
| `ARBORA-FLEET-R127` | `ARBORA-FLEET-R127` (a connector without a reported version never satisfies a next-release case) | n/a: the bundled catalogue is the only input | n/a: one refresh reads one admitted set | n/a: the controller adds and withdraws whole prompts | n/a: a refresh is repeatable | n/a: bounded by the catalogue size | n/a: serving is read-only | n/a: the pin moves with the release |
| `ARBORA-FLEET-R128` | `ARBORA-FLEET-R128` (an uncovered agent fails the build) | n/a: the bundled catalogue is the only input | n/a: one refresh reads one admitted set | n/a: the controller adds and withdraws whole prompts | n/a: a refresh is repeatable | n/a: bounded by the catalogue size | n/a: serving is read-only | n/a: the pin moves with the release |
| `ARBORA-FLEET-R100.3` | ARBORA-FLEET-R100.3 | n/a: covered by the dependency rows | ARBORA-FLEET-R100.3 | n/a: the row reports the engine or connector answer unchanged | ARBORA-FLEET-R100.3 | n/a: bounded by the limits of the row | ARBORA-FLEET-R100.3 | n/a: no stored format of arbora changes |
| `ARBORA-FLEET-R135.1` | ARBORA-FLEET-R135.1 | n/a: covered by the dependency rows | ARBORA-FLEET-R135.1 | n/a: the row reports the engine or connector answer unchanged | ARBORA-FLEET-R135.1 | n/a: bounded by the limits of the row | ARBORA-FLEET-R135.1 | n/a: no stored format of arbora changes |
| `ARBORA-FLEET-R135.2` | ARBORA-FLEET-R135.2 | n/a: covered by the dependency rows | ARBORA-FLEET-R135.2 | n/a: the row reports the engine or connector answer unchanged | ARBORA-FLEET-R135.2 | n/a: bounded by the limits of the row | ARBORA-FLEET-R135.2 | n/a: no stored format of arbora changes |
| `ARBORA-FLEET-R136.1` | ARBORA-FLEET-R136.1 | n/a: covered by the dependency rows | ARBORA-FLEET-R136.1 | n/a: the row reports the engine or connector answer unchanged | ARBORA-FLEET-R136.1 | n/a: bounded by the limits of the row | ARBORA-FLEET-R136.1 | n/a: no stored format of arbora changes |

| `ARBORA-FLEET-R121` | ARBORA-FLEET-R121 (an entry without a dotted id, a tool name or a uri, or with both a tool and a uri, is refused and listed in `refused_declarations`) | ARBORA-FLEET-R121 (no declaration captured: `NO_DECLARATIONS_CAPTURED`) | ARBORA-FLEET-R121 (providers are re-read on every call, so an admission racing a call binds one or the other, never a mixture) | ARBORA-FLEET-R121 (one provider's refused entry never hides another provider's good entry) | ARBORA-FLEET-R121 (a capability call is the same governed `fleet.call`; its idempotency is the tool's) | ARBORA-FLEET-R121 (the declaration list is bounded per connector) | ARBORA-FLEET-R121 (the caller's scopes and the effect gate of `fleet.call` apply unchanged) | ARBORA-FLEET-R121 (a release that drops a capability makes it unavailable on the next call; the previous release restores it) |
| `ARBORA-FLEET-R122` | ARBORA-FLEET-R122 (a card with a missing field or an unknown category is no card) | ARBORA-FLEET-R122 (no declaration or no admitted pack: no widget, no enforcement) | ARBORA-FLEET-R122 (the dashboard reads the declarations each discovery) | ARBORA-FLEET-R122 (a bad card of one connector does not hide the cards of the others) | ARBORA-FLEET-R122 (discovery is a pure read) | n/a: bounded by the registry | ARBORA-FLEET-R122 (an unadmitted connector never enforces a protocol: `UNSUPPORTED_ENFORCEMENT`) | ARBORA-FLEET-R122 (a new release changes the card on its next onboarding) |
| `ARBORA-FLEET-R123` | ARBORA-FLEET-R123 (an unreadable declaration clears that connector's declaration only) | ARBORA-FLEET-R123 (a refused release keeps the last good declaration) | ARBORA-FLEET-R123 (onboarding of one connector does not touch another's declaration) | ARBORA-FLEET-R123 (only the failing connector is marked) | ARBORA-FLEET-R123 (a repeated refused release leaves the same state) | n/a: the pass has its own timeouts | n/a: no authority change | ARBORA-FLEET-R123 (rollback is publishing the previous release; removal is `Declarations.forget`) |
| `ARBORA-FLEET-R124` | ARBORA-FLEET-R124 (a literal that cannot be parsed is reported and fails) | ARBORA-FLEET-R124 (no registry: SKIPPED locally, CANNOT RUN under CI) | n/a: the scan is a pure read | n/a: all files are scanned or the gate fails | n/a: pure read | ARBORA-FLEET-R124 (the scan reads each tracked file once) | n/a: no authority | ARBORA-FLEET-R124 (a registry that gains a connector forbids its name from the next run) |
| `ARBORA-FLEET-R125` | n/a: the fixture ships valid releases and one unreadable declaration | n/a: the second connector is the fixture's only dependency | ARBORA-FLEET-R125 (the second connector serves at every step) | ARBORA-FLEET-R125 (a refused release marks only the fixture) | n/a: each step is a new release | n/a: no deadline of its own | n/a: the proof runs the real dispatch gate | ARBORA-FLEET-R125 (rollback, upgrade and removal are steps of the proof) |
| `ARBORA-FLEET-R126` | n/a: the choice is validated as a text map by the config model | ARBORA-FLEET-R126 (an unadmitted server never provides) | n/a: no new authority | ARBORA-FLEET-R126 (a removed connector drops its choice) | n/a: the choice is configuration | n/a: no deadline of its own | n/a: the typed refusal is the enforcement | ARBORA-FLEET-R126 (removal returns the capability to the single or ambiguous state) |
| `ARBORA-FLEET-R129` | ARBORA-FLEET-R129 (a store failure refuses UNAVAILABLE; no provider refuses CAPABILITY_UNAVAILABLE) | ARBORA-FLEET-R129 (a failed read refuses before any write) | ARBORA-FLEET-R126 (the credential capabilities bind one provider) | ARBORA-FLEET-R129 (a rerun finds the written keys present) | ARBORA-FLEET-R129 (the same plan replays to the same result) | n/a: bounded by the 64-key limit | ARBORA-FLEET-R121 (the capability binding) | n/a: no ontology change |
| `ARBORA-FLEET-R129.1` | ARBORA-FLEET-R129.1 (an illegal pair is refused with the machine's typed code) | n/a: the machine needs no dependency of its own | ARBORA-FLEET-R129.1 (one writer wins by compare-and-set on the stored state) | ARBORA-FLEET-R129.1 (a refused edge leaves the stored state unchanged) | ARBORA-FLEET-R129.1 (a repeated event finds the moved state and refuses) | n/a: no deadline of its own | ARBORA-FLEET-R129.1 (the guard names the roles that may fire the event) | n/a: the stored state values are unchanged by the row |
| `ARBORA-FLEET-R100.1` | ARBORA-FLEET-R100.1 (an illegal pair is refused with the machine's typed code) | n/a: the machine needs no dependency of its own | ARBORA-FLEET-R100.1 (one writer wins by compare-and-set on the stored state) | ARBORA-FLEET-R100.1 (a refused edge leaves the stored state unchanged) | ARBORA-FLEET-R100.1 (a repeated event finds the moved state and refuses) | n/a: no deadline of its own | ARBORA-FLEET-R100.1 (the guard names the roles that may fire the event) | n/a: the stored state values are unchanged by the row |
| `ARBORA-FLEET-R127.1` | ARBORA-FLEET-R127.1 (an illegal pair is refused with the machine's typed code) | n/a: the machine needs no dependency of its own | ARBORA-FLEET-R127.1 (one writer wins by compare-and-set on the stored state) | ARBORA-FLEET-R127.1 (a refused edge leaves the stored state unchanged) | ARBORA-FLEET-R127.1 (a repeated event finds the moved state and refuses) | n/a: no deadline of its own | ARBORA-FLEET-R127.1 (the guard names the roles that may fire the event) | n/a: the stored state values are unchanged by the row |
| `ARBORA-FLEET-R127.2` | ARBORA-FLEET-R127.2 (an illegal pair is refused with the machine's typed code) | n/a: the machine needs no dependency of its own | ARBORA-FLEET-R127.2 (one writer wins by compare-and-set on the stored state) | ARBORA-FLEET-R127.2 (a refused edge leaves the stored state unchanged) | ARBORA-FLEET-R127.2 (a repeated event finds the moved state and refuses) | n/a: no deadline of its own | ARBORA-FLEET-R127.2 (the guard names the roles that may fire the event) | n/a: the stored state values are unchanged by the row |
| `ARBORA-FLEET-R102.1` | ARBORA-FLEET-R102.1 (an illegal pair is refused with the machine's typed code) | n/a: the machine needs no dependency of its own | ARBORA-FLEET-R102.1 (one writer wins by compare-and-set on the stored state) | ARBORA-FLEET-R102.1 (a refused edge leaves the stored state unchanged) | ARBORA-FLEET-R102.1 (a repeated event finds the moved state and refuses) | n/a: no deadline of its own | ARBORA-FLEET-R102.1 (the guard names the roles that may fire the event) | n/a: the stored state values are unchanged by the row |
| `ARBORA-FLEET-R103` | ARBORA-FLEET-R103 (a malformed request is refused like an unknown proof) | ARBORA-FLEET-R103 (an engine or a registration that cannot be read is a refusal) | ARBORA-FLEET-R103 (one of many parallel redemptions gets the answer) | ARBORA-FLEET-R103 (a used up proof stays used up when a later check fails) | ARBORA-FLEET-R103 (a repeated redemption is refused) | ARBORA-FLEET-R103 (a proof ends with its call) | ARBORA-FLEET-R103 (another connector gets no answer) | ARBORA-FLEET-R103 (a restart voids open proofs, and a connector without an identity gets the used up reference) |
| `ARBORA-FLEET-R103.1` | ARBORA-FLEET-R103.1 (a malformed request is refused like an unknown proof) | ARBORA-FLEET-R103.1 (an engine or a registration that cannot be read is a refusal) | ARBORA-FLEET-R103.1 (one of many parallel redemptions gets the answer) | ARBORA-FLEET-R103.1 (a used up proof stays used up when a later check fails) | ARBORA-FLEET-R103.1 (a repeated redemption is refused) | ARBORA-FLEET-R103.1 (a proof ends with its call) | ARBORA-FLEET-R103.1 (another connector gets no answer) | ARBORA-FLEET-R103.1 (a restart voids open proofs, and a connector without an identity gets the used up reference) |
| `ARBORA-FLEET-R103.2` | ARBORA-FLEET-R103.2 (a malformed request is refused like an unknown proof) | ARBORA-FLEET-R103.2 (an engine or a registration that cannot be read is a refusal) | ARBORA-FLEET-R103.2 (one of many parallel redemptions gets the answer) | ARBORA-FLEET-R103.2 (a used up proof stays used up when a later check fails) | ARBORA-FLEET-R103.2 (a repeated redemption is refused) | ARBORA-FLEET-R103.2 (a proof ends with its call) | ARBORA-FLEET-R103.2 (another connector gets no answer) | ARBORA-FLEET-R103.2 (a restart voids open proofs, and a connector without an identity gets the used up reference) |
| `ARBORA-FLEET-R103.3` | ARBORA-FLEET-R103.3 (an unknown field or an unencrypted address does not render) | ARBORA-FLEET-R103.3 (without the keys of the issuer arbora refuses the token) | n/a: a render has no state | n/a: a render writes one document set | n/a: a render has no retry | ARBORA-FLEET-R103.3 (the token lives ten minutes) | ARBORA-FLEET-R103.3 (each connector has its own account) | ARBORA-FLEET-R103.3 (switched off, nothing changes) |
| `ARBORA-FLEET-R103.4` | ARBORA-FLEET-R103.4 (a group without a count or an end is refused) | ARBORA-FLEET-R103.4 (without the atomic step no group approval is offered) | ARBORA-FLEET-R103.4 (parallel calls never pass the count) | ARBORA-FLEET-R103.4 (a call that failed keeps its place used) | ARBORA-FLEET-R103.4 (a repeated call takes no second place) | ARBORA-FLEET-R103.4 (the group ends at its end time) | ARBORA-FLEET-R103.4 (only the named tools and targets are covered) | n/a: existing approvals cover one call |
| `ARBORA-FLEET-R052.1` | ARBORA-FLEET-R052.1 (a malformed argument refuses before the engine call) | n/a: the engine method is a released dependency | n/a: a pure read | n/a: the report is passed through whole | n/a: a read | n/a: no deadline of its own | ARBORA-FLEET-R052.1 (the operation holds the read scope) | n/a: no migration |
| `ARBORA-FLEET-R054` | ARBORA-FLEET-R054 (an invalid seed propagates the SEED_* refusal) | n/a: the seed_part entries are a released engine shape | n/a: one onboarding per connector at a time | n/a: the pack imports whole or refuses | n/a: a repeat import records the same digest | n/a: no deadline of its own | n/a: the pack is attested before import | n/a: no migration |
| `ARBORA-FLEET-R073.1` | ARBORA-FLEET-R073.1 (a filter the engine rejects refuses) | n/a: the engine component search is a released dependency | n/a: a read | n/a: one page or none | n/a: a read | n/a: a page is bounded | n/a: reads stay tenant scoped | n/a: no migration |
| `ARBORA-FLEET-R073.2` | n/a: the probe takes no caller input | ARBORA-FLEET-R073.1 (the filtered read) | n/a: one probe per server at a time | n/a: a failed probe keeps the previous digest | n/a: a probe is repeatable | n/a: the cache holds digests only | n/a: no tool row is cached | n/a: no migration |
| `ARBORA-FLEET-R084` | n/a: the read takes no input | ARBORA-FLEET-R084 (an unbound city port or gateway refuses UNAVAILABLE) | n/a: a pure read | n/a: the layout is derived whole | n/a: a read | n/a: one batched group read | n/a: the read holds fleet:read | n/a: arbora stores nothing |
| `ARBORA-FLEET-R130` | ARBORA-FLEET-R130 (an action with no client method fails the manifest check) | ARBORA-FLEET-R130 (the installed client is the reference) | n/a: the check is a static read | n/a: the manifest is checked whole | n/a: the check is a pure read | n/a: the check has no deadline of its own | n/a: the check holds no authority | ARBORA-FLEET-R130 (a client upgrade re-runs the check) |
| `ARBORA-FLEET-R131` | ARBORA-FLEET-R131 (an anchor that is not a class fails the test) | ARBORA-FLEET-R131 (the installed ontology is the reference) | n/a: the check is a static read | n/a: the fixture is read whole | n/a: the check is a pure read | n/a: the check has no deadline of its own | n/a: the check holds no authority | ARBORA-FLEET-R131 (a pack upgrade re-runs the check) |
| `ARBORA-FLEET-R132` | ARBORA-FLEET-R132 (an engine that refuses the method refuses UNAVAILABLE naming it) | ARBORA-FLEET-R132 (no receipt source falls back to `no_receipt`) | n/a: the read is a single call | n/a: the read returns whole or refuses | n/a: the read is a pure read | n/a: the read has the deadline of an engine call | ARBORA-FLEET-R132 (the read runs under the caller's session) | n/a: the receipt shape is the client's own |
| `ARBORA-FLEET-R133` | ARBORA-FLEET-R133 (a kind outside the engine set raises before the wire) | ARBORA-FLEET-R133 (the installed engine is the reference) | n/a: the checks run one at a time | n/a: each check stands alone | n/a: the checks are pure reads of a test engine | n/a: the checks have no deadline of their own | n/a: the checks hold no authority | ARBORA-FLEET-R133 (an engine upgrade re-runs the checks) |
| `ARBORA-FLEET-R134` | ARBORA-FLEET-R134 (a marker with no live guard fails the test) | ARBORA-FLEET-R134 (the guards of `arbora/pin_lag/` are the reference) | n/a: the check is a static read | n/a: the check reads the tree whole | n/a: the check is a pure read | n/a: the check has no deadline of its own | n/a: the check holds no authority | n/a: no state migrates |
| `ARBORA-FLEET-R140.1` | n/a: the pipeline refuses invalid input first | ARBORA-FLEET-R015 | n/a: each call carries its own state | n/a: the pipeline owns the partial failure | n/a: the door adds no retry | n/a: the row sets no timer | n/a: the pipeline owns authentication | n/a: the row adds no stored shape |
| `ARBORA-FLEET-R140.2` | n/a: the pipeline refuses invalid input first | n/a: the annotation arrives with the child catalog | n/a: the annotation is read per call | n/a: the classifier reads one annotation | ARBORA-FLEET-R015.6 | n/a: the row sets no timer | ARBORA-FLEET-R015.6 | n/a: the row adds no stored shape |
| `ARBORA-FLEET-R140.3` | n/a: the pipeline refuses invalid input first | n/a: the held lease is the prerequisite | n/a: one dispatch per accepted call | n/a: dispatch starts only after the probe | n/a: a retry re-probes the same lease | n/a: the lease expiry bounds the wait | n/a: the identity family owns the decision door | n/a: the row adds no stored shape |
| `ARBORA-FLEET-R140.4` | n/a: the row changes no input path | ARBORA-FLEET-R140.1 | n/a: the answer is one per call | n/a: the refusal is the child's answer | n/a: the door adds no retry | n/a: the door sets no timer | n/a: the code passes, not the authority | n/a: the row adds no stored shape |
| `ARBORA-FLEET-R140.5` | n/a: the pipeline refuses invalid input first | ARBORA-FLEET-R140.3 | n/a: one handler serves every door | ARBORA-FLEET-R140.1 | n/a: a retry re-enters the one handler | n/a: the row sets no timer | n/a: the pipeline owns authentication | n/a: the row adds no stored shape |
| `ARBORA-FLEET-R140.6` | n/a: the test drives valid calls only | ARBORA-FLEET-R140.2 | n/a: the count is per call | n/a: the row changes no production code | n/a: the test reruns clean | n/a: the row sets no timer | n/a: the row adds no authority surface | n/a: the test-only row |
| `ARBORA-FLEET-R140.7` | n/a: the battery drives valid calls | ARBORA-FLEET-R140.1 | n/a: the battery runs one phase at a time | n/a: a failed run fails the gate | n/a: the battery reruns clean | n/a: the cap is the limit this row states | n/a: the row adds no authority surface | n/a: the row adds no stored shape |

## State machine rows (2026-12)

- `ARBORA-FLEET-R129.1`: `tests/api/test_secrets_sync_machine.py::test_legal_edge` (L1, planned), one parameter id per edge; `tests/api/test_secrets_sync_machine.py::test_every_illegal_pair_is_refused` (L1, planned); `tests/api/test_secrets_sync_machine.py::test_a_value_stored_after_the_first_read_is_kept` (L2, planned); `tests/api/test_secrets_sync_machine.py::test_a_failed_key_stops_the_run_before_the_next_write` (L2, planned); `tests/formal/test_secrets_sync_writes_only_absent.py::test_the_theorem_checks_against_the_current_model` (L1, planned).
- `ARBORA-FLEET-R100.1`: `tests/test_usecase_run_machine.py::test_legal_edge` (L1), one parameter id per edge; `tests/test_usecase_run_machine.py::test_every_illegal_pair_is_refused` (L1); `tests/test_usecase_run_machine.py::test_a_later_phase_is_refused_until_the_acts_of_the_earlier_one_are_done` (L2); `tests/test_usecase_run_machine.py::test_a_denied_or_expired_approval_refuses_the_run` (L2); `tests/formal/test_usecase_act_follows_approval.py::test_the_theorem_checks_against_the_current_model` (L1); `tests/test_usecase_run_gate.py::test_a_run_goes_through_its_phases_and_ends_answered` (L2); `tests/test_usecase_run_gate.py::test_a_denied_or_lapsed_or_open_approval_does_not_open_the_phase` (L2); `tests/test_usecase_run_gate.py::test_every_phase_request_of_a_rendered_run_carries_its_run_and_phase` (L1); `tests/test_usecase_run_gate.py::test_a_lease_issued_for_another_call_or_tenant_or_run_is_unbound` (L2); `tests/test_usecase_run_gate.py::test_a_second_concurrent_phase_writer_gets_a_revision_conflict` (L2); `tests/test_usecase_run_gate.py::test_the_record_round_trips_and_a_stale_write_is_refused` (L2).
- `ARBORA-FLEET-R127.1`: `tests/test_usecase_prompts.py::test_each_serving_edge_changes_the_served_set_once` (L1, planned), one parameter id per edge; `tests/test_usecase_prompts.py::test_an_unchanged_refresh_sends_no_notice` (L1, planned); `tests/test_usecase_prompts.py::test_a_planned_case_never_leaves_hidden` (L1, planned); `tests/ontology/test_served_case_description.py::test_classes_roll_up_to_the_core_classes` (L2, planned).
- `ARBORA-FLEET-R127.2`: `tests/fleet/test_admission_projection.py::test_each_combination_of_the_three_machines_gives_one_value` (L1, planned); `tests/fleet/test_admission_projection.py::test_the_binder_and_the_multiplexer_never_disagree` (L2, planned); `tests/fleet/test_admission_projection.py::test_a_quarantined_connector_is_not_admitted` (L1, planned).
- `ARBORA-FLEET-R102.1`: `tests/fleet/test_list_change_ledger.py::test_legal_edge` (L1, planned), one parameter id per edge; `tests/fleet/test_list_change_ledger.py::test_every_illegal_pair_is_refused` (L1, planned); `tests/fleet/test_list_change_ledger.py::test_a_failed_send_is_retried_on_the_next_request` (L2, planned); `tests/fleet/test_list_change_ledger.py::test_no_boolean_pending_flag_remains` (L1, planned).

## Owner rows filed for the 3.3.7 seams

Each entry names the test that proves the row Outcome.

- `ARBORA-FLEET-R100.3`: `tests/fleet/test_usecase_install.py::test_one_parent_approval_covers_each_pack_by_digest_and_not_a_pack_outside_the_list` (new: `tests/fleet/test_usecase_install.py`) (L2, planned) proves the Outcome.
  - Tests: `tests/fleet/test_usecase_install.py::test_one_parent_approval_covers_each_pack_by_digest_and_not_a_pack_outside_the_list`
  - Fixture: `usecase_two_packs`, a use case needing packs P1 and P2, an engine double with the governed machine, and a third pack P3 outside the list.
  - Asserts: one parent and two children are proposed; approving the parent moves both children to `Approved`; the run continues only after both; P3 gets its own proposal.
  - Negative: a pack whose digest differs from the covered digest refuses GOVERNED_DIGEST_MISMATCH; an approval by the proposer refuses GOVERNED_APPROVER_NOT_AUTHORIZED or GOVERNED_SELF_APPROVAL as the engine decides.
- `ARBORA-FLEET-R135.1`: `tests/fleet/test_pack_admission_governed.py::test_ensure_kinds_proposes_each_declaration_once_and_skips_an_unchanged_one` (new: `tests/fleet/test_pack_admission_governed.py`) (L2, planned) proves the Outcome.
  - Tests: `tests/fleet/test_pack_admission_governed.py::test_ensure_kinds_proposes_each_declaration_once_and_skips_an_unchanged_one`
  - Fixture: `kinds_engine_double`, an engine with no declarations then with both declared.
  - Asserts: the first start proposes both kinds with the fields above; the second start proposes none.
  - Negative: an engine that does not know the kind after the declaration refuses GOVERNED_KIND_UNKNOWN and the start reports the pack flow unavailable, never admits without the kind.
- `ARBORA-FLEET-R135.2`: `tests/fleet/test_pack_admission_governed.py::test_a_pack_imports_only_after_a_distinct_approver_and_only_once_for_the_reviewed_digest` (new: `tests/fleet/test_pack_admission_governed.py`) (L3, planned) proves the Outcome.
  - Tests: `tests/fleet/test_pack_admission_governed.py::test_a_pack_imports_only_after_a_distinct_approver_and_only_once_for_the_reviewed_digest`
  - Fixture: `pack_engine_double`, the governed machine double, one pack with digest D1 and a swapped copy with digest D2.
  - Asserts: no import before approval; after approval `begin` imports once and `finish_ok` is reported; the manifest kinds register by reference; the old direct handler is absent from the registry.
  - Negative: D2 after approval refuses GOVERNED_DIGEST_MISMATCH and imports nothing; a second `begin` refuses GOVERNED_ALREADY_SPENT; the proposer approving refuses GOVERNED_SELF_APPROVAL.
- `ARBORA-FLEET-R136.1`: `tests/fleet/test_tenant_provision_governed.py::test_one_operator_approval_covers_the_twelve_kinds_and_the_default_packs` (new: `tests/fleet/test_tenant_provision_governed.py`) (L2, planned) proves the Outcome.
  - Tests: `tests/fleet/test_tenant_provision_governed.py::test_one_operator_approval_covers_the_twelve_kinds_and_the_default_packs`
  - Fixture: `tenant_engine_double` with the governed machine and a sole operator.
  - Asserts: one parent action with 12 plus the default pack covers; approval moves each child to `Approved`; `begin` runs once.
  - Negative: the proposer approving without declared self approval refuses GOVERNED_SELF_APPROVAL; a second `begin` refuses GOVERNED_ALREADY_SPENT.
