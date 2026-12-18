# ARBORA-DATA-MARKET — test and acceptance contract

Tests use local graph-engine and PostgreSQL/MariaDB fixtures plus a deterministic
market provider stub. No test depends on a private network, operator inventory,
real brokerage account, or live notification channel. Keep source fixtures
small, versioned, and synthetic.

| ID | Level | Scenario and expected evidence |
|---|---|---|
| SC-01 | unit | Reject unknown `intent`, oversized limit/depth, malformed source ID, extra request fields; zero downstream calls. |
| SC-02 | integration | Declared FK, inferred join and proposal, approved ontology class, owning app, and view/mapping impact return with stable IDs, catalog revision, provenance, and bounded `truncated` flag. |
| SC-03 | security | Tenant B asks for A's source or guessed table: same nonrevealing result as absent table, zero engine dispatch for denied scope. |
| SC-04 | contract | Missing/incompatible graph-engine schema capability or no approved catalog returns typed `UNAVAILABLE`; no fabricated facts. |
| SC-05 | served | MCP and REST requests on the same fixture yield equivalent normalized response and correlation/audit record. |
| AD-01 | unit | Dry-run computes requirements and rollback steps without mutation or connector retirement. |
| AD-02 | integration | Local Postgres and MariaDB fixture each pass catalog, mapping, conformance, parity and activation with explicit approval. |
| AD-03 | negative | Unapproved mapping, broad grant, missing conformance or missing rollback proof blocks approval and causes no attach call. |
| AD-04 | failure | Inject failure at each attach/verify/activate transition; routing restores old path and connector stays active. Unknown detach effect remains reconcilable. |
| AD-05 | durability | Duplicate idempotency key and restart/replay produce one admission record and one attach effect. Concurrent admissions for the same app serialize. |
| AD-06 | security | Tenant B cannot inspect, approve, or roll back tenant A's admission; no source calls on denial. |
| FI-01 | contract | Market response contains exact decimal strings, source, as-of, currency/unit, session, and staleness; bounded range/rows/time. |
| FI-02 | security | `finance:read` denial and missing tenant/account binding cause zero provider calls for market/position reads. Two tenants never share account responses. |
| FI-03 | parity | REST and MCP finance routes use the same service and normalized result/error; no second provider client. |
| FI-04 | schedule | Backfill and scan replay with same run key yield one work item; DST spring/fall cases follow specified policy. |
| FI-05 | explanation | All numerical claims cite input IDs; absent facts are labelled unknown; output cannot authorize order. |
| FI-06 | event | Duplicate/out-of-order finance events and process restart yield one user-visible delivery per subscriber/channel, durable cursor and retry receipt. |
| FI-07 | safety | Alerts and DCA-due messages cannot invoke paper or live order endpoints; hostile event payload is rejected. |
| FI-08 | paper | Without `finance:paper-trade`, tenant-bound account and lease, paper submit returns typed failure before any provider effect. Repeated valid key yields one receipt. |
| FI-09 | isolation | Concurrent A/B market reads, schedules, and alerts preserve tenant scoping and data minimization. |
| FI-10 | DCA recurrence and execution | Duplicate due events, DST ambiguity and worker restart create one proposal per plan revision/occurrence. Paused or revoked plans create no effect. Paper mode uses a paper grant/lease. Live mode without a human-approved exact preview and connector lease creates no provider call. Changed quote, amount, account, mode or policy invalidates the prior approval. An uncertain connector outcome enters reconciliation and is not blindly resent. |

## Fresh checkout execution

1. Clone `arbora` and follow this repository's `AGENTS.md` for `uv sync
   --extra test`. The release workflow supplies pinned public sibling
   dependencies; a local contributor may use published packages or clone their
   public sources using the repository's documented setup.
2. Start fixture graph engine and disposable PostgreSQL/MariaDB services with
   public test configuration. Seed synthetic `sample_app.customer` and
   `sample_app.order` tables and a fake provider account per tenant. Generate
   no fixture with real account or source data.
3. Run focused unit/contract tests, then `uv run pytest`, `uv run ruff check .`,
   `uv run ruff format --check .`, `uv run mypy arbora`, and the applicable
   repository hooks. Run `uvx pre-commit run --all-files` at both stages.
4. Start one Arbora server and call both MCP and REST surfaces with A/B
   identities. Capture sanitized request IDs, response schemas, denied-call
   counters, restart/replay results, and the exact tested revision.

## Acceptance record

| Check | Revision / command / artifact | Result |
|---|---|---|
| SC-01–05 | pending | NOT RUN |
| AD-01–06 | pending | NOT RUN |
| FI-01–10 | pending | NOT RUN |
| full repository quality gates | pending | NOT RUN |
| served local fixture | pending | NOT RUN |

Mark delivery `LANDED` only from a merged default-branch revision. Mark
acceptance `ACCEPTED` only after all applicable rows pass on that revision.

## Spec-audit rollup tests

- ARBORA-DATA-MARKET-R007: the hot-path proof test passes and the typed refusal leaves no effect.


## Wallet producer and consumer acceptance

`tests/api/test_order_confirmation.py::test_wallet_proof_confirmation_and_replay` binds ARBORA-DATA-MARKET-R007.1 through R007.6.
Start Arbora, the actual SDK verifier and a synthetic connector with a running durable graph authority.
Enter both REST and MCP with the same authenticated caller and approved plan; observe exactly one controlled provider mutation.
Repeat with missing confirmation, invalid signature, changed payload, wrong account/network/tenant, expired proof and revoked key; observe zero mutations.
Remove each trust, verifier or durable-binding dependency and assert typed UNAVAILABLE before provider mutation.
Submit concurrent duplicates, then restart and replay; read the original receipt and assert no second effect.
Assert equivalent transport errors and matching audit, proof, confirmation and effect references without raw signatures or secrets.
These are planned served acceptance cases, not runtime evidence supplied by this specification change.


### Served immutable-intent acceptance

Start from an immutable durable change set produced by `GovernedWriteBack.dry_run`; its business fields and effect key define P.

1. POST /api/v1/ops/{op_id} with phase=prepare, params=P and null plan_ref, confirmation_ref and wallet_proof.
   Return frozen P, plan_ref, plan_digest, change-set ID/digest and effect key; assert zero provider effects.
2. POST the same operation with phase=confirm, unchanged P, returned plan_ref and the explicit authenticated human confirmation action.
   Persist the confirmation reference and unchanged P; assert zero effects and an unconsumed execution lease.
3. Sign the returned canonical SDK payload with a synthetic trusted key, after confirmation.
   Insert WalletProofRequest and confirmation metadata into the envelope without changing P.
4. POST the same operation with phase=`execute` and the completed envelope; require independent EG authorization and SDK verification.
   Assert the prepare, confirmation, SDK, plan validation, audit and reservation records contain the same plan_digest.
   Assert exactly one provider mutation and its durable receipt. Repeat the entire flow through MCP tools/call.
5. Change account, destination, amount, network, mode, operation or any nested business term after confirmation.
   Each change must yield PLAN_MISMATCH before dispatch, even if the attacker signs the changed intent with a trusted key.
   At the connector boundary, a binding mismatch yields scope_mismatch and zero effects.
6. Insert a valid proof into an unchanged confirmed P; assert neither recursive hashing nor PLAN_MISMATCH occurs.
   A changed signature, proof digest or confirmation association fails its separate validation without changing the computed intent digest.
7. Race two identical envelopes, restart and replay; read the same durable receipt without another effect.
   Missing envelope wiring, unavailable authority and uncertain completion refuse or reconcile without another submission.

These are required future served tests using the existing named acceptance cases. No runtime acceptance result is available.

<!-- spec-definition-patch:eg66-reads -->
## Structured marketplace reads (ARBORA-DATA-MARKET-R003.1–R003.6)

These are required future tests; no runtime result is claimed. The tests run
through the real mounted Arbora surfaces with an instrumented local provider.

- **FI-11 — registration and request schema:** `tests/mcp_server/test_data_market_reads_served.py::test_all_nine_operations_have_closed_v1_schemas` (planned) checks all nine operation IDs and closed request schemas. It pins resource filters and limit bounds. It covers the 512-byte cursor cap, ID grammar, and the 1–200-byte NFC query cap. It checks search fields and fixed ordering. It rejects extra keys before provider calls. (planned)
- **FI-12 — projection and metadata:** `tests/mcp_server/test_data_market_reads_served.py::test_v1_projections_preserve_metadata_and_paginate_deterministically` (planned) pins exact page/get/item keys and nullability. It checks decimal strings and UTC timestamps. It checks source/session/currency/unit/freshness/provenance and cursor continuation. It rejects provider-only keys. Arbora preserves unknown metadata as explicit null or unknown where allowed. Arbora never synthesizes these values. (planned)
- **FI-13 — authority refusal:** `tests/mcp_server/test_data_market_reads_served.py::test_denials_and_malformed_requests_precede_provider_calls` (planned) tests tenant A/B and missing or mismatched accounts on the real routes. REST calls `POST /api/v1/ops/markets.list`. MCP sends JSON-RPC `tools/call` to `POST /mcp` with `name: ask` and `arguments.op: markets.list`. Denials use R010, make zero provider calls, and reveal no cross-tenant records. (planned)
- **FI-14 — route parity:** `tests/mcp_server/test_data_market_reads_served.py::test_rest_post_and_mcp_tools_call_share_the_finance_port` (planned) exercises both registered entrypoints. Equivalent requests use one `finance_read_port`. Results and refusals normalize identically and retain audit correlation. (planned)
- **FI-15 — effect isolation:** `tests/mcp_server/test_data_market_reads_served.py::test_read_operations_never_reserve_or_submit_effects` (planned) spies on paper submission and effect reservations. Reads carry only `Effect.READ` and reach neither path. (planned)
- **FI-16 — paper submission preservation:** `tests/mcp_server/test_data_market_reads_served.py::test_paper_submit_keeps_separate_authority_and_receipt` (planned) retains parent R003 and FI-08 prerequisites: `finance:paper-trade`, verified account, lease, and idempotency. Denials cause no effect. A repeated valid key yields one receipt. Preserve R017.2 ownership. (planned)
- **FI-17 — unavailable dependency:** `tests/mcp_server/test_data_market_reads_served.py::test_missing_scope_or_provider_is_unavailable` (planned) verifies that a missing `finance:read` scope, `finance_read_port`, or resource capability returns typed unavailable before dispatch. The operation never fabricates an empty result. (planned)

The route contract is the generic v1 `POST /api/v1/ops/{op_id}` registered by `create_api_application`, and the `/mcp` streamable-HTTP JSON-RPC `tools/call` path invoking `ask` with an operation ID and params. Both require explicit composition and contract admission. The current process has not activated those finance bindings; these tests remain future acceptance.
<!-- /spec-definition-patch -->

## Row coverage

Each active row has one planned or existing proving test. A test that does not yet exist is planned; the row stays SPECIFIED until it lands.

| Row | Proving test |
|---|---|
| `ARBORA-DATA-MARKET-R001.1` | `tests/finance/test_receipts_served.py::test_receipt_claims_once_and_survives_a_new_port` |
| `ARBORA-DATA-MARKET-R002` | `tests/finance/test_scheduler_served.py::test_dst_and_replay_run_each_occurrence_once` |
| `ARBORA-DATA-MARKET-R004` | `tests/data_apps/test_admission_served.py::test_failed_admission_rolls_back_without_retiring_prior_connector` |
| `ARBORA-DATA-MARKET-R005` | `tests/gateway/test_schema_context_served.py::test_each_intent_over_http_and_mcp_and_unsupported_source` |
| `ARBORA-DATA-MARKET-R006` | `tests/finance/test_dca_served.py::test_replay_and_clock_drift_yield_one_proposal_and_missed_is_reported` |
| `ARBORA-DATA-MARKET-R007.1` | `tests/api/test_order_confirmation.py::test_models_bind_exact_intent_and_exclude_proof` |
| `ARBORA-DATA-MARKET-R007.2` | `tests/api/test_order_confirmation.py::test_digest_is_stable_across_signing_and_retries_reuse_effect_key` |
| `ARBORA-DATA-MARKET-R007.3` | `tests/api/test_order_confirmation.py::test_operations_are_registered_and_envelope_is_shared_over_http_and_mcp` |
| `ARBORA-DATA-MARKET-R007.4` | `tests/api/test_order_confirmation.py::test_each_refusal_code_reaches_no_provider_mutation` |
| `ARBORA-DATA-MARKET-R007.5` | `tests/api/test_order_confirmation.py::test_audit_joins_authorization_and_proof_digest_without_secrets` |
| `ARBORA-DATA-MARKET-R007.6` | `tests/api/test_order_confirmation.py::test_wallet_proof_confirmation_and_replay` |
| `ARBORA-DATA-MARKET-R003.1` | `tests/mcp_server/test_data_market_reads_served.py::test_markets_reads_served` |
| `ARBORA-DATA-MARKET-R003.2` | `tests/mcp_server/test_data_market_reads_served.py::test_events_reads_served` |
| `ARBORA-DATA-MARKET-R003.3` | `tests/mcp_server/test_data_market_reads_served.py::test_orders_reads_served` |
| `ARBORA-DATA-MARKET-R003.4` | `tests/mcp_server/test_data_market_contracts.py::test_projection_keys_types_and_cursor_binding` |
| `ARBORA-DATA-MARKET-R003.5` | `tests/mcp_server/test_data_market_reads_served.py::test_two_tenant_denials_make_zero_provider_calls` |
| `ARBORA-DATA-MARKET-R003.6` | `tests/mcp_server/test_data_market_reads_served.py::test_both_routes_share_provider_dispatch_and_isolate_effects` |
| `ARBORA-DATA-MARKET-R003.7` | `tests/mcp_server/test_orders_submit_paper_served.py::test_paper_submit_is_planned_keyed_and_tenant_bound` |
| `ARBORA-DATA-MARKET-R003.8` | `tests/mcp_server/test_market_compute_served.py::test_signal_ops_over_http_and_mcp` |
| `ARBORA-DATA-MARKET-R003.9` | `tests/api/test_market_size.py::test_size_and_abstain_over_http_and_mcp` |
| `ARBORA-DATA-MARKET-R003.10` | `tests/api/test_market_evaluate.py::test_market_evaluate_over_http_and_mcp` |
| `ARBORA-DATA-MARKET-R003.11` | `tests/api/test_market_positions.py::test_positions_carry_provenance` |
| `ARBORA-DATA-MARKET-R003.12` | `tests/mcp_server/test_market_compute_served.py::test_research_kernel_ops_over_http_and_mcp` |
| `ARBORA-DATA-MARKET-R003.13` | `tests/mcp_server/test_market_compute_served.py::test_sizing_and_shift_over_http_and_mcp` |
| `ARBORA-DATA-MARKET-R003.14` | `tests/mcp_server/test_market_compute_served.py::test_banking_ops_over_http_and_mcp` |
| `ARBORA-DATA-MARKET-R003.15` | `tests/mcp_server/test_finance_guide_served.py::test_projection_matches_skill_revision_header` |
| `ARBORA-DATA-MARKET-R007.7` | `tests/api/test_order_confirmation.py::test_stage_confirm_promote` |
| `ARBORA-DATA-MARKET-R008` | `tests/api/test_market_forecast_served.py::test_sample_is_stored_with_probabilistic_flag` |
| `ARBORA-DATA-MARKET-R009` | Roll-up of its children. |
| `ARBORA-DATA-MARKET-R009.1` | `tests/api/test_market_performance.py::test_card_is_verbatim_unavailable_never_zero_and_refuses_unverified_binding` |
| `ARBORA-DATA-MARKET-R009.2` | `tests/api/test_market_instrument_detail.py::test_rates_and_dividends_tabs_and_unknown_listing` |
| `ARBORA-DATA-MARKET-R009.3` | `tests/api/test_market_recommendation.py::test_recommendation_cites_evidence_abstains_and_has_no_order_field` |
| `ARBORA-DATA-MARKET-R009.4` | `tests/api/test_finance_receipts_list.py::test_states_filter_by_tenant_and_paper_stays_paper` |
| `ARBORA-DATA-MARKET-R009.5` | `tests/api/test_finance_import_served.py::test_preview_reports_mapping_and_row_errors_without_cell_contents` |
| `ARBORA-DATA-MARKET-R009.6` | `tests/api/test_finance_import_served.py::test_commit_is_idempotent_by_digest_and_refuses_errors` |
| `ARBORA-DATA-MARKET-R009.7` | `tests/api/test_markets_app_served.py::test_markets_journey_over_mcp_and_http` |
| `ARBORA-DATA-MARKET-R009.8` | `tests/api/test_payments_ledger.py::test_ledger_entries_are_closed_and_carry_refusal_code_without_write_path` |
| `ARBORA-DATA-MARKET-R009.9` | `tests/finance/test_read_models.py::test_market_item_carries_class_key_or_null_and_list_filters_by_it` |

## Failure modes

| Row | Invalid input | Missing dependency | Concurrency or race | Partial failure | Retry and idempotency | Timeout or limit | Authz boundary | Upgrade, migration, rollback |
|---|---|---|---|---|---|---|---|---|
| `ARBORA-DATA-MARKET-R001.1` | ARBORA-DATA-MARKET-R001.1 (an unknown kind or an empty tenant or key raises before any send). | n/a: an engine failure propagates and the caller acknowledges nothing. | ARBORA-DATA-MARKET-R001.1 (the engine refuses a second claim with TRANSITION_REFUSED). | n/a: an engine failure propagates before the caller acknowledges, so the work repeats. | ARBORA-DATA-MARKET-R001.1 (the receipt id is a digest of tenant, kind and key). | n/a: the engine client owns the call deadline. | n/a: the port sends as the verified caller, so the tenant is the caller's. | n/a: the engine owns the FinanceReceipt node and its machine. |
| `ARBORA-DATA-MARKET-R002` | ARBORA-DATA-MARKET-R002 (a bad trigger or zone is INVALID_ARGUMENT). | ARBORA-DATA-MARKET-R002 (a missing schedule is SCHEDULE_NOT_FOUND and backfill or explain is UNAVAILABLE). | ARBORA-DATA-MARKET-R001.1 (the receipt claim admits one run per occurrence key). | ARBORA-DATA-MARKET-R001.1 (an engine failure leaves the receipt unclaimed for the next run). | ARBORA-DATA-MARKET-R001.1 (a replayed occurrence key is a duplicate and runs nothing). | n/a: an interval trigger has a 60 second minimum. | ARBORA-DATA-MARKET-R002 (a lost owner grant is SCOPE_REQUIRED). | n/a: the schedule node and receipts live in the engine. |
| `ARBORA-DATA-MARKET-R004` | ARBORA-DATA-MARKET-R004 (a plan with blockers is POLICY_DENIED). | ARBORA-DATA-MARKET-R004 (a missing registration refuses and the run rolls back). | ARBORA-DATA-MARKET-R004 (a second active run or a concurrent move is CONFLICT). | ARBORA-DATA-MARKET-R004 (a failed probe or crash detaches the new source and rolls back). | ARBORA-DATA-MARKET-R004 (the run id is the plan digest, so a replay finds the run). | n/a: parity samples at most data_apps.parity_sample keys. | ARBORA-DATA-MARKET-R004 (retirement needs its own approval). | ARBORA-DATA-MARKET-R004 (an engine without the detach or parity method is UNAVAILABLE). |
| `ARBORA-DATA-MARKET-R005` | ARBORA-DATA-MARKET-R005 (the request model admits only the five intents). | ARBORA-DATA-MARKET-R005 (an engine without schema_context is UNAVAILABLE). | n/a: a read holds no shared state. | n/a: a read writes nothing. | n/a: a read repeats safely. | n/a: the engine client owns the call deadline. | n/a: the invoke pipeline checks graph:read before the handler runs. | n/a: the read projects the engine answer and stores nothing. |
| `ARBORA-DATA-MARKET-R006` | ARBORA-DATA-MARKET-R006 (a bad plan or trigger is INVALID_ARGUMENT). | ARBORA-DATA-MARKET-R006 (an unbound paper door is UNAVAILABLE). | ARBORA-DATA-MARKET-R006 (a plan write at a stale revision is CONFLICT). | ARBORA-DATA-MARKET-R006 (a failed sizing or fill yields DCA_MISSED and is never doubled). | ARBORA-DATA-MARKET-R001.1 (a replayed occurrence key claims nothing). | n/a: the schedule body bounds each run to its due occurrences. | ARBORA-DATA-MARKET-R006 (an undelegated service fill is SUBJECT_ACCESS_DENIED). | n/a: the plan and receipts live in engine nodes. |
| `ARBORA-DATA-MARKET-R007.1` | ARBORA-DATA-MARKET-R007.3 (a malformed change is INVALID_ARGUMENT). | n/a: the models are pure data types. | n/a: immutable models share no state. | n/a: building a model writes nothing. | n/a: the same intent gives the same identity. | n/a: model building is bounded by the request size. | ARBORA-DATA-MARKET-R007.2 (EG authorization is required before dispatch). | n/a: the intent shape comes from the SDK contract version. |
| `ARBORA-DATA-MARKET-R007.2` | ARBORA-DATA-MARKET-R007.4 (an altered intent is PLAN_MISMATCH). | ARBORA-DATA-MARKET-R007.4 (an absent verifier or binding is UNAVAILABLE). | ARBORA-DATA-MARKET-R007.6 (concurrent retries read one effect receipt). | ARBORA-DATA-MARKET-R007.4 (an uncertain prior effect enters reconciliation). | ARBORA-DATA-MARKET-R007.2 (a retry reuses the effect key). | n/a: the effect reservation owns its expiry. | ARBORA-DATA-MARKET-R007.4 (an invalid proof is POLICY_DENIED). | n/a: the digest function comes from the SDK contract. |
| `ARBORA-DATA-MARKET-R007.3` | ARBORA-DATA-MARKET-R007.4 (a malformed change is INVALID_ARGUMENT). | ARBORA-DATA-MARKET-R007.3 (an uncomposed change port is UNAVAILABLE). | ARBORA-DATA-MARKET-R007.6 (concurrent retries read one effect receipt). | ARBORA-DATA-MARKET-R007.4 (a refused request reaches no provider mutation). | ARBORA-DATA-MARKET-R007.2 (a retry reuses the effect key). | n/a: the effect journal settles each external effect once. | ARBORA-DATA-MARKET-R007.4 (an invalid proof is POLICY_DENIED). | n/a: registration is code and holds no stored state. |
| `ARBORA-DATA-MARKET-R007.4` | ARBORA-DATA-MARKET-R007.4 (each SDK reason maps to one code, else POLICY_DENIED). | ARBORA-DATA-MARKET-R007.4 (an absent verifier, envelope or trust is UNAVAILABLE). | ARBORA-DATA-MARKET-R007.6 (concurrent retries read one effect receipt). | ARBORA-DATA-MARKET-R007.4 (no refused request reaches provider mutation). | ARBORA-DATA-MARKET-R007.4 (an uncertain prior effect is reconciled, never retried blind). | n/a: the refusal is decided before any provider call. | ARBORA-DATA-MARKET-R007.4 (an invalid proof is POLICY_DENIED). | n/a: the reason table is code. |
| `ARBORA-DATA-MARKET-R007.5` | ARBORA-DATA-MARKET-R007.4 (a refused request is audited with its code). | ARBORA-DATA-MARKET-R007.4 (an absent authority is UNAVAILABLE). | n/a: each request writes its own audit record. | ARBORA-DATA-MARKET-R007.4 (a refused request reaches no provider mutation). | n/a: a retry of the same effect key reads the same receipt. | n/a: the audit write is part of the request. | ARBORA-DATA-MARKET-R007.5 (only identifiers join the record, never a secret). | n/a: the audit record gains optional join fields only. |
| `ARBORA-DATA-MARKET-R007.6` | ARBORA-DATA-MARKET-R007.4 (each tampered request yields no effect). | ARBORA-DATA-MARKET-R007.4 (an unavailable producer yields no effect). | ARBORA-DATA-MARKET-R007.6 (concurrent retries read the same effect receipt). | ARBORA-DATA-MARKET-R007.4 (a refused request reaches no provider mutation). | ARBORA-DATA-MARKET-R007.6 (a restart reads the same effect receipt). | n/a: an expired proof is refused before dispatch. | ARBORA-DATA-MARKET-R007.4 (a revoked key is POLICY_DENIED). | n/a: a test module holds no stored state. |
| `ARBORA-DATA-MARKET-R003.1` | ARBORA-DATA-MARKET-R003.1 (an unlisted field or a bad bound is INVALID_ARGUMENT). | ARBORA-DATA-MARKET-R003.5 (an unverified binding is UNAVAILABLE before dispatch). | n/a: a read holds no shared state. | n/a: a read writes nothing. | n/a: a read repeats safely. | n/a: the governed fleet call owns the venue deadline, and no answer is UNAVAILABLE. | ARBORA-DATA-MARKET-R003.5 (tenant and account come from verified authority). | ARBORA-DATA-MARKET-R003.4 (schema_version 1 pins the envelope). |
| `ARBORA-DATA-MARKET-R003.2` | ARBORA-DATA-MARKET-R003.2 (an unlisted field or a bad bound is INVALID_ARGUMENT). | ARBORA-DATA-MARKET-R003.5 (an unverified binding is UNAVAILABLE before dispatch). | n/a: a read holds no shared state. | n/a: a read writes nothing. | n/a: a read repeats safely. | n/a: the governed fleet call owns the venue deadline, and no answer is UNAVAILABLE. | ARBORA-DATA-MARKET-R003.5 (tenant and account come from verified authority). | ARBORA-DATA-MARKET-R003.4 (schema_version 1 pins the envelope). |
| `ARBORA-DATA-MARKET-R003.3` | ARBORA-DATA-MARKET-R003.3 (an unlisted field or a bad bound is INVALID_ARGUMENT). | ARBORA-DATA-MARKET-R003.5 (an unverified binding is UNAVAILABLE before dispatch). | n/a: a read holds no shared state. | n/a: a read writes nothing. | n/a: a read repeats safely. | n/a: the governed fleet call owns the venue deadline, and no answer is UNAVAILABLE. | ARBORA-DATA-MARKET-R003.5 (tenant and account come from verified authority). | ARBORA-DATA-MARKET-R003.4 (schema_version 1 pins the envelope). |
| `ARBORA-DATA-MARKET-R003.4` | ARBORA-DATA-MARKET-R003.4 (a cursor that fails its binding is INVALID_ARGUMENT). | n/a: projection reads only the venue answer. | n/a: a read holds no shared state. | n/a: a read writes nothing. | n/a: a read repeats safely. | n/a: projection is bounded by the page limit. | ARBORA-DATA-MARKET-R003.4 (the cursor binds tenant and account). | ARBORA-DATA-MARKET-R003.4 (schema_version 1 pins the keys). |
| `ARBORA-DATA-MARKET-R003.5` | ARBORA-DATA-MARKET-R003.5 (a caller-selected identity is INVALID_ARGUMENT). | ARBORA-DATA-MARKET-R003.5 (an unbound port or unverified binding is UNAVAILABLE). | n/a: a read holds no shared state. | n/a: a read writes nothing. | n/a: a read repeats safely. | n/a: the refusal happens before any provider call. | ARBORA-DATA-MARKET-R003.5 (tenant and account come from verified authority). | n/a: authority is resolved per request. |
| `ARBORA-DATA-MARKET-R003.6` | ARBORA-DATA-MARKET-R003.1 (an unlisted field is INVALID_ARGUMENT). | ARBORA-DATA-MARKET-R003.6 (an uncomposed port is UNAVAILABLE). | n/a: composition runs once at host start. | n/a: composition writes no stored record. | n/a: a restart composes the same bindings. | n/a: composition makes no network call. | ARBORA-DATA-MARKET-R003.6 (read handlers cannot reserve a lease or reach submission). | n/a: registration is code. |
| `ARBORA-DATA-MARKET-R003.7` | ARBORA-DATA-MARKET-R003.7 (a live mode value is POLICY_DENIED). | ARBORA-DATA-MARKET-R003.5 (an unverified binding is UNAVAILABLE before any provider call). | n/a: the effect reservation admits one submission per key. | ARBORA-DATA-MARKET-R007.4 (an uncertain prior effect is reconciled, never retried blind). | ARBORA-DATA-MARKET-R003.7 (the idempotency key replays the first receipt). | n/a: the governed fleet call owns the venue deadline. | ARBORA-DATA-MARKET-R003.7 (the subject check resolves the tenant-bound account). | n/a: the receipt is the governed effect record. |
| `ARBORA-DATA-MARKET-R003.8` | ARBORA-DATA-MARKET-R003.8 (a body that fails the engine request shape is INVALID_ARGUMENT). | n/a: a pinned release without the engine method refuses UNAVAILABLE naming it. | n/a: a read holds no shared state. | n/a: a compute read writes nothing. | n/a: the engine computes the same answer for the same request. | n/a: the engine client owns the call deadline. | ARBORA-DATA-MARKET-R003.6 (read handlers need only finance:read and reach no submission). | n/a: requests follow the engine's generated request shapes. |
| `ARBORA-DATA-MARKET-R003.9` | ARBORA-DATA-MARKET-R003.9 (a policy or request that fails its shape is INVALID_ARGUMENT). | n/a: a pinned release without the engine method refuses UNAVAILABLE naming it. | n/a: a read holds no shared state. | n/a: a compute read writes nothing. | n/a: the engine computes the same answer for the same request. | n/a: the engine client owns the call deadline. | ARBORA-DATA-MARKET-R003.6 (read handlers need only finance:read and reach no submission). | n/a: requests follow the engine's generated request shapes. |
| `ARBORA-DATA-MARKET-R003.10` | ARBORA-DATA-MARKET-R003.10 (a request over the value ceiling is INVALID_ARGUMENT). | n/a: a pinned release without the engine method refuses UNAVAILABLE naming it. | n/a: a read holds no shared state. | n/a: a compute read writes nothing. | n/a: the engine computes the same answer for the same request. | ARBORA-DATA-MARKET-R003.10 (the value ceiling bounds each request). | ARBORA-DATA-MARKET-R003.6 (read handlers need only finance:read and reach no submission). | n/a: requests follow the engine's generated request shapes. |
| `ARBORA-DATA-MARKET-R003.11` | ARBORA-DATA-MARKET-R003.11 (a figure without provenance is FIGURE_PROVENANCE_MISSING). | ARBORA-DATA-MARKET-R003.11 (an unverified binding is ACCOUNT_BINDING_UNVERIFIED). | n/a: a read holds no shared state. | n/a: a read writes nothing. | n/a: a read repeats safely. | n/a: the engine client owns the call deadline. | ARBORA-DATA-MARKET-R003.5 (the account comes from verified authority). | n/a: figures follow the engine projection. |
| `ARBORA-DATA-MARKET-R003.12` | ARBORA-DATA-MARKET-R003.12 (engine input codes pass through). | n/a: a pinned release without the engine method refuses UNAVAILABLE naming it. | n/a: a read holds no shared state. | n/a: a compute read writes nothing. | n/a: the engine computes the same answer for the same request. | n/a: the engine client owns the call deadline. | ARBORA-DATA-MARKET-R003.6 (read handlers need only finance:read and reach no submission). | n/a: requests follow the engine's generated request shapes. |
| `ARBORA-DATA-MARKET-R003.13` | ARBORA-DATA-MARKET-R003.13 (engine input codes pass through). | n/a: a pinned release without the engine method refuses UNAVAILABLE naming it. | n/a: a read holds no shared state. | n/a: a compute read writes nothing. | n/a: the engine computes the same answer for the same request. | n/a: the engine client owns the call deadline. | ARBORA-DATA-MARKET-R003.6 (read handlers need only finance:read and reach no submission). | n/a: requests follow the engine's generated request shapes. |
| `ARBORA-DATA-MARKET-R003.14` | ARBORA-DATA-MARKET-R003.14 (a float in a minor-unit field is INVALID_ARGUMENT). | n/a: a pinned release without the engine method refuses UNAVAILABLE naming it. | n/a: a read holds no shared state. | n/a: a compute read writes nothing. | n/a: the engine computes the same answer for the same request. | n/a: the engine client owns the call deadline. | ARBORA-DATA-MARKET-R003.6 (read handlers need only finance:read and reach no submission). | n/a: requests follow the engine's generated request shapes. |
| `ARBORA-DATA-MARKET-R003.15` | ARBORA-DATA-MARKET-R003.15 (a missing or unparsable revision header is UNAVAILABLE). | ARBORA-DATA-MARKET-R003.15 (an unreachable resource is UNAVAILABLE). | n/a: a read holds no shared state. | n/a: a read writes nothing. | n/a: a read repeats safely. | n/a: the governed fleet resource read owns the deadline. | n/a: the invoke pipeline checks finance:read before the handler runs. | n/a: the projection model is closed and versioned with the guide. |
| `ARBORA-DATA-MARKET-R007.7` | ARBORA-DATA-MARKET-R007.4 (a malformed request is INVALID_ARGUMENT). | ARBORA-DATA-MARKET-R007.7 (an engine without the proposal methods is UNAVAILABLE). | n/a: the engine proposal machine orders concurrent promotes. | n/a: one engine call per operation. | n/a: both calls send an idempotent engine request. | n/a: the engine client owns the call deadline. | ARBORA-DATA-MARKET-R007.7 (the verified caller is the approver). | n/a: the proposal lives in the engine. |
| `ARBORA-DATA-MARKET-R008` | ARBORA-DATA-MARKET-R008 (provider codes pass through unchanged). | ARBORA-DATA-MARKET-R008 (a pinned release without the adapters is UNAVAILABLE). | n/a: each sample is one provider call and one ingest. | n/a: the record is stored only after the provider answers. | ARBORA-DATA-MARKET-R008 (the engine replays the stored forecast by its record digest). | n/a: the governed fleet call owns the provider deadline. | ARBORA-DATA-MARKET-R008 (a caller without the finance scope is FORECAST_ADMISSION_DENIED). | n/a: the record lives in the engine. |
| `ARBORA-DATA-MARKET-R009.1` | ARBORA-DATA-MARKET-R009.1 (an unknown benchmark is BENCHMARK_UNKNOWN). | ARBORA-DATA-MARKET-R009.1 (a pinned release without FinancePerformance is UNAVAILABLE). | n/a: a read holds no shared state. | n/a: a read writes nothing. | n/a: a read repeats safely. | n/a: the engine client owns the call deadline. | ARBORA-DATA-MARKET-R009.1 (an unverified binding refuses before any engine call). | n/a: the card follows the engine projection. |
| `ARBORA-DATA-MARKET-R009.2` | ARBORA-DATA-MARKET-R009.2 (an absent or foreign listing is LISTING_NOT_FOUND). | ARBORA-DATA-MARKET-R009.2 (a pinned release without the dividends op is UNAVAILABLE). | n/a: a read holds no shared state. | n/a: a read writes nothing. | n/a: a read repeats safely. | n/a: the governed fleet call owns the venue deadline. | ARBORA-DATA-MARKET-R003.5 (tenant and account come from verified authority). | n/a: the result follows the engine projection. |
| `ARBORA-DATA-MARKET-R009.3` | ARBORA-DATA-MARKET-R009.3 (an unmapped strategy is STRATEGY_NOT_MAPPED). | ARBORA-DATA-MARKET-R009.3 (a malformed strategy result is UNAVAILABLE). | n/a: a read holds no shared state. | n/a: a read writes nothing. | n/a: a read repeats safely. | n/a: the governed fleet call owns the tool deadline. | ARBORA-DATA-MARKET-R003.5 (tenant and account come from verified authority). | n/a: the closed result model is versioned with the strategy. |
| `ARBORA-DATA-MARKET-R009.4` | ARBORA-DATA-MARKET-R009.4 (a bad filter or limit is INVALID_ARGUMENT). | ARBORA-DATA-MARKET-R009.4 (a malformed engine result is UNAVAILABLE). | n/a: a read holds no shared state. | n/a: a read writes nothing. | n/a: a read repeats safely. | n/a: limit caps the page at 200 items. | ARBORA-DATA-MARKET-R009.4 (the request carries the caller's tenant key). | n/a: receipts follow the engine receipt machine. |
| `ARBORA-DATA-MARKET-R009.5` | ARBORA-DATA-MARKET-R009.5 (a digest that does not match the file is DIGEST_MISMATCH). | ARBORA-DATA-MARKET-R009.5 (a pinned release without the SDK preview is UNAVAILABLE). | n/a: the preview node is created if absent, so two previews keep one node. | n/a: the preview node is written only after parsing. | n/a: the preview id derives from the digest and mapping. | n/a: the file size bounds parsing. | n/a: the invoke pipeline checks finance:track before the handler runs. | n/a: the preview node is JSON in the engine. |
| `ARBORA-DATA-MARKET-R009.6` | ARBORA-DATA-MARKET-R009.6 (a preview with errors is PREVIEW_HAS_ERRORS). | ARBORA-DATA-MARKET-R009.6 (an unknown preview is PREVIEW_NOT_FOUND). | n/a: the receipt node is created if absent for the digest. | ARBORA-DATA-MARKET-R009.6 (the receipt is written after ingest, so a failed ingest leaves no receipt). | ARBORA-DATA-MARKET-R009.6 (a second commit of a digest returns the first receipt). | n/a: the file size bounds the import. | ARBORA-DATA-MARKET-R009.6 (an account other than the verified binding is ACCOUNT_BINDING_UNVERIFIED). | n/a: the receipt is JSON in the engine. |
| `ARBORA-DATA-MARKET-R009.7` | ARBORA-DATA-MARKET-R009.5 (a digest mismatch refuses the preview). | ARBORA-DATA-MARKET-R009.1 (an unavailable engine method refuses the read). | n/a: the journey runs its steps in order. | ARBORA-DATA-MARKET-R009.6 (a failed ingest leaves no receipt). | ARBORA-DATA-MARKET-R009.6 (the repeat import returns the first receipt). | n/a: the test uses recorded doubles. | ARBORA-DATA-MARKET-R009.1 (an unverified binding refuses before any engine call). | n/a: a test holds no stored state. |
| `ARBORA-DATA-MARKET-R009.8` | ARBORA-DATA-MARKET-R009.8 (a cursor outside 1 to 512 bytes or a bad filter is refused). | ARBORA-DATA-MARKET-R009.8 (a malformed provider result is UNAVAILABLE). | n/a: a read holds no shared state. | n/a: a read writes nothing. | n/a: a read repeats safely. | n/a: limit caps the page at 100 entries. | ARBORA-DATA-MARKET-R003.5 (tenant and account come from verified authority). | n/a: the closed entry model is versioned with the operation. |
| `ARBORA-DATA-MARKET-R009.9` | ARBORA-DATA-MARKET-R003.4 (a cursor that fails its binding is INVALID_ARGUMENT). | n/a: projection reads only the venue answer. | n/a: a read holds no shared state. | n/a: a read writes nothing. | n/a: a read repeats safely. | n/a: projection is bounded by the page limit. | ARBORA-DATA-MARKET-R003.5 (tenant and account come from verified authority). | ARBORA-DATA-MARKET-R003.4 (schema_version 1 keeps the key additive). |
