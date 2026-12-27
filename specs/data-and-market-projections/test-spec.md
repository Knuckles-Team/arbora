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

- **FI-11 — registration and request schema:** `tests/mcp_server/test_data_market_reads_served.py::test_all_nine_operations_have_closed_v1_schemas` checks all nine operation IDs and closed request schemas. It pins resource filters and limit bounds. It covers the 512-byte cursor cap, ID grammar, and the 1–200-byte NFC query cap. It checks search fields and fixed ordering. It rejects extra keys before provider calls. (planned)
- **FI-12 — projection and metadata:** `tests/mcp_server/test_data_market_reads_served.py::test_v1_projections_preserve_metadata_and_paginate_deterministically` pins exact page/get/item keys and nullability. It checks decimal strings and UTC timestamps. It checks source/session/currency/unit/freshness/provenance and cursor continuation. It rejects provider-only keys. Arbora preserves unknown metadata as explicit null or unknown where allowed. Arbora never synthesizes these values. (planned)
- **FI-13 — authority refusal:** `tests/mcp_server/test_data_market_reads_served.py::test_denials_and_malformed_requests_precede_provider_calls` tests tenant A/B and missing or mismatched accounts on the real routes. REST calls `POST /api/v1/ops/markets.list`. MCP sends JSON-RPC `tools/call` to `POST /mcp` with `name: ask` and `arguments.op: markets.list`. Denials use R010, make zero provider calls, and reveal no cross-tenant records. (planned)
- **FI-14 — route parity:** `tests/mcp_server/test_data_market_reads_served.py::test_rest_post_and_mcp_tools_call_share_the_finance_port` exercises both registered entrypoints. Equivalent requests use one `finance_read_port`. Results and refusals normalize identically and retain audit correlation. (planned)
- **FI-15 — effect isolation:** `tests/mcp_server/test_data_market_reads_served.py::test_read_operations_never_reserve_or_submit_effects` spies on paper submission and effect reservations. Reads carry only `Effect.READ` and reach neither path. (planned)
- **FI-16 — paper submission preservation:** `tests/mcp_server/test_data_market_reads_served.py::test_paper_submit_keeps_separate_authority_and_receipt` retains parent R003 and FI-08 prerequisites: `finance:paper-trade`, verified account, lease, and idempotency. Denials cause no effect. A repeated valid key yields one receipt. Preserve R017.2 ownership. (planned)
- **FI-17 — unavailable dependency:** `tests/mcp_server/test_data_market_reads_served.py::test_missing_scope_or_provider_is_unavailable` verifies that a missing `finance:read` scope, `finance_read_port`, or resource capability returns typed unavailable before dispatch. The operation never fabricates an empty result. (planned)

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
| `ARBORA-DATA-MARKET-R006` | `tests/finance/test_dca_served.py::test_replay_and_clock_drift_yield_one_proposal_and_missed_is_reported` (planned) |
| `ARBORA-DATA-MARKET-R006.1` | `tests/finance/test_dca_served.py::test_no_plan_is_started_replaced_or_resumed` |
| `ARBORA-DATA-MARKET-R007.1` | `tests/api/test_order_confirmation.py::test_models_bind_exact_intent_and_exclude_proof` (planned) |
| `ARBORA-DATA-MARKET-R007.2` | `tests/api/test_order_confirmation.py::test_digest_is_stable_across_signing_and_retries_reuse_effect_key` (planned) |
| `ARBORA-DATA-MARKET-R007.3` | `tests/api/test_order_confirmation.py::test_operations_are_registered_and_envelope_is_shared_over_http_and_mcp` (planned) |
| `ARBORA-DATA-MARKET-R007.4` | `tests/api/test_order_confirmation.py::test_each_refusal_code_reaches_no_provider_mutation` (planned) |
| `ARBORA-DATA-MARKET-R007.5` | `tests/api/test_order_confirmation.py::test_audit_joins_authorization_and_proof_digest_without_secrets` (planned) |
| `ARBORA-DATA-MARKET-R007.6` | `tests/api/test_order_confirmation.py::test_wallet_proof_confirmation_and_replay` (planned) |
| `ARBORA-DATA-MARKET-R003.1` | `tests/mcp_server/test_data_market_reads_served.py::test_markets_reads_served` |
| `ARBORA-DATA-MARKET-R003.2` | `tests/mcp_server/test_data_market_reads_served.py::test_events_reads_served` |
| `ARBORA-DATA-MARKET-R003.3` | `tests/mcp_server/test_data_market_reads_served.py::test_orders_reads_served` |
| `ARBORA-DATA-MARKET-R003.4` | `tests/mcp_server/test_data_market_contracts.py::test_projection_keys_types_and_cursor_binding` |
| `ARBORA-DATA-MARKET-R003.5` | `tests/mcp_server/test_data_market_reads_served.py::test_two_tenant_denials_make_zero_provider_calls` |
| `ARBORA-DATA-MARKET-R003.6` | `tests/mcp_server/test_data_market_reads_served.py::test_both_routes_share_provider_dispatch_and_isolate_effects` |
| `ARBORA-DATA-MARKET-R003.7` | `tests/mcp_server/test_orders_submit_paper_served.py::test_paper_submit_is_planned_keyed_and_tenant_bound` and `tests/test_real_boot_paper_order.py` |
| `ARBORA-DATA-MARKET-R003.8` | `tests/mcp_server/test_market_compute_served.py::test_signal_ops_over_http_and_mcp` |
| `ARBORA-DATA-MARKET-R003.9` | `tests/api/test_market_size.py::test_size_and_abstain_over_http_and_mcp` |
| `ARBORA-DATA-MARKET-R003.10` | `tests/api/test_market_evaluate.py::test_market_evaluate_over_http_and_mcp` |
| `ARBORA-DATA-MARKET-R003.11` | `tests/api/test_market_positions.py::test_positions_carry_provenance` |
| `ARBORA-DATA-MARKET-R003.12` | `tests/mcp_server/test_market_compute_served.py::test_research_kernel_ops_over_http_and_mcp` |
| `ARBORA-DATA-MARKET-R003.13` | `tests/mcp_server/test_market_compute_served.py::test_sizing_and_shift_over_http_and_mcp` |
| `ARBORA-DATA-MARKET-R003.14` | `tests/mcp_server/test_market_compute_served.py::test_banking_ops_over_http_and_mcp` |
| `ARBORA-DATA-MARKET-R003.15` | `tests/mcp_server/test_finance_guide_served.py::test_projection_matches_skill_revision_header` |
| `ARBORA-DATA-MARKET-R007.7` | `tests/api/test_order_confirmation.py::test_stage_confirm_promote` (planned) |
| `ARBORA-DATA-MARKET-R008` | `tests/api/test_market_forecast_served.py::test_sample_is_stored_with_probabilistic_flag` |
| `ARBORA-DATA-MARKET-R009` | Roll-up of its children. |
| `ARBORA-DATA-MARKET-R009.1` | `tests/api/test_market_performance.py::test_card_is_verbatim_unavailable_never_zero_and_refuses_unverified_binding` |
| `ARBORA-DATA-MARKET-R009.2` | `tests/api/test_market_instrument_detail.py::test_rates_and_dividends_tabs_and_unknown_listing` |
| `ARBORA-DATA-MARKET-R009.3` | `tests/api/test_market_recommendation.py::test_recommendation_cites_evidence_abstains_and_has_no_order_field` |
| `ARBORA-DATA-MARKET-R009.4` | `tests/api/test_finance_receipts_list.py`, `tests/api/test_offered_operations.py::test_the_receipts_have_one_door_and_it_names_whose_they_are` and, on a real engine, `tests/test_real_boot_governance.py::test_each_person_reads_their_own_receipts_and_an_administrator_all` |
| `ARBORA-DATA-MARKET-R009.5` | `tests/api/test_finance_import_served.py::test_preview_reports_mapping_and_row_errors_without_cell_contents` |
| `ARBORA-DATA-MARKET-R009.6` | `tests/api/test_finance_import_served.py::test_commit_is_idempotent_by_digest_and_refuses_errors` |
| `ARBORA-DATA-MARKET-R009.7` | `tests/api/test_markets_app_served.py::test_markets_journey_over_mcp_and_http` (planned) |
| `ARBORA-DATA-MARKET-R009.8` | `tests/api/test_payments_ledger.py::test_ledger_entries_are_closed_and_carry_refusal_code_without_write_path` |
| `ARBORA-DATA-MARKET-R009.9` | `tests/finance/test_read_models.py::test_market_item_carries_class_key_or_null_and_list_filters_by_it` |

## Row test entries

- `ARBORA-DATA-MARKET-R007.8`: `tests/api/test_recommendation_order_outlet.py::test_no_order_path_bypasses_the_stage_door` (planned; a recommendation from any source exists only as a staged proposal; no call path places an order directly)
- `ARBORA-DATA-MARKET-R006`: `tests/finance/test_dca_served.py::test_replay_and_clock_drift_yield_one_proposal_and_missed_is_reported` (planned; one proposal per occurrence under replay and clock drift; a missed occurrence reports `DCA_MISSED`)
- `ARBORA-DATA-MARKET-R006.1`: `tests/finance/test_dca_served.py::test_no_plan_is_started_replaced_or_resumed`, `tests/finance/test_dca_served.py::test_only_its_owner_or_an_administrator_pauses_a_plan`, `tests/finance/test_schedule_host_served.py::test_a_due_plan_is_refused_with_the_reason_before_anything_is_claimed`
- `ARBORA-DATA-MARKET-R001.1`: `tests/finance/test_receipts_served.py::test_receipt_claims_once_and_survives_a_new_port` (one node per key and a refused second claim against a recording engine)

## Failure modes

| Row | Invalid input | Missing dependency | Concurrency or race | Partial failure | Retry and idempotency | Timeout or limit | Authz boundary | Upgrade, migration, rollback |
|---|---|---|---|---|---|---|---|---|
| `ARBORA-DATA-MARKET-R007.8` | `ARBORA-DATA-MARKET-R007.7` (an order intent that is not a staged proposal never reaches the door) | `ARBORA-DATA-MARKET-R006` (the recurring plans are one recommendation source through the door) | n/a: the proposal snapshot is atomic; the engine's admission boundary owns it | `ARBORA-DATA-MARKET-R007` (a failed order stays a proposal; no half-placed order) | `ARBORA-DATA-MARKET-R007.7` (stage, confirm and promote are idempotent per proposal) | n/a: no new limit; the outlet rides the served stage operation | `ARBORA-DATA-MARKET-R007` (the human confirmation is the approver boundary) | n/a: no migration; the outlet binding is enforced at the door |
| `ARBORA-DATA-MARKET-R006.1` | `ARBORA-DATA-MARKET-R006.1` (a plan is stored or resumed and refused with the reason) | `ARBORA-DATA-MARKET-R002` (the schedule body that asks first) | n/a: a pause swaps by revision | n/a: nothing is claimed before the refusal | n/a: a refusal writes nothing | n/a: no limit of its own | `ARBORA-DATA-MARKET-R006.1` (a plan of somebody else is not there) | n/a: stored plans stay as they are |
| `ARBORA-DATA-MARKET-R006` | `ARBORA-DATA-MARKET-R006` (a plan outside its bounds refuses INVALID_ARGUMENT) | `ARBORA-DATA-MARKET-R001.1` (the claim receipt the proposal lands on) | `ARBORA-DATA-MARKET-R001.1` (the claim receipt makes each occurrence single-winner) | n/a: one occurrence yields one proposal or none; no half proposal | `ARBORA-DATA-MARKET-R006` (replay and clock drift yield the same proposal key and one proposal) | n/a: the schedule body owns timing; a missed occurrence reports `DCA_MISSED` | `ARBORA-DATA-MARKET-R006` (the owner has to hold the right and the account at every run) | n/a: no migration; plan revisions re-claim their occurrences |
| `ARBORA-DATA-MARKET-R001.1` | `ARBORA-DATA-MARKET-R001.1` (a second claim of the same key is refused TRANSITION_REFUSED) | n/a: the engine machine is the only dependency; an engine failure propagates to the caller | `ARBORA-DATA-MARKET-R001.1` (CreateNodeIfAbsent makes concurrent claims single-winner) | n/a: an engine failure propagates and the caller does not acknowledge; no half receipt | `ARBORA-DATA-MARKET-R001.1` (claim_receipt returns true once per key; a repeat claim is refused) | n/a: no new limit; the receipt send rides the engine port | n/a: the tenant is the verified caller's; the port sends as the caller | n/a: no migration; the engine machine edges are pinned per release |
| `ARBORA-DATA-MARKET-R007.9` | ARBORA-DATA-MARKET-R007.9 (an illegal pair is refused with the machine's typed code) | n/a: the machine needs no dependency of its own | ARBORA-DATA-MARKET-R007.9 (one writer wins by compare-and-set on the stored state) | ARBORA-DATA-MARKET-R007.9 (a refused edge leaves the stored state unchanged) | ARBORA-DATA-MARKET-R007.9 (a repeated event finds the moved state and refuses) | n/a: no deadline of its own | ARBORA-DATA-MARKET-R007.9 (the guard names the roles that may fire the event) | n/a: the stored state values are unchanged by the row |
| `ARBORA-DATA-MARKET-R003.16` | `ARBORA-DATA-MARKET-R003.16` (a missing, empty or malformed declaration is refused) | n/a: the captured declaration is in memory | n/a: a read of one binding | n/a: refused before the call, so nothing is half done | n/a: the operation's own key settles a repeat | n/a: no deadline of its own | `ARBORA-DATA-MARKET-R003.16` (only the entry of an accepted pack counts) | `ARBORA-DATA-MARKET-R003.16` (a connector without the field gets no order) |

## State machine rows (2026-12)

- `ARBORA-DATA-MARKET-R007.9`: `tests/finance/test_order_outlet_machine.py::test_legal_edge` (L1, planned), one parameter id per edge; `tests/finance/test_order_outlet_machine.py::test_every_illegal_pair_is_refused` (L1, planned); `tests/finance/test_order_outlet_machine.py::test_a_live_mode_request_is_refused_with_its_own_code` (L1, planned); `tests/finance/test_order_outlet_machine.py::test_no_money_call_runs_while_the_outlet_is_closed` (L2, planned); `tests/formal/test_money_only_through_confirmed_paper_door.py::test_the_theorem_checks_against_the_current_model` (L1, planned).
- `ARBORA-DATA-MARKET-R003.16`: `tests/api/test_finance_served.py::test_no_order_goes_to_a_tool_that_does_not_declare_paper_mode` (L1).
