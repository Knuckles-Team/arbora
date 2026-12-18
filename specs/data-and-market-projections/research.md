# ARBORA-DATA-MARKET — Research

## Grounding

- Entry point: `arbora/api/ops/registry_factory.py:17` (`get_registry`) registers the finance, compute, detail, import, receipts and change operations.
- Read handlers: `arbora/api/ops/finance.py:247` (`_authority`) resolves tenant and account before `arbora/api/ops/finance.py:308` (`handle_markets_list`) and its siblings.
- Read port: `arbora/api/domain/finance/fleet_read_port.py:99` (`FleetFinanceReadPort`), bound by `arbora/mcp_server/served_invocation.py:812`.
- Projections: `arbora/api/domain/finance/read_models.py:219` (`project_market`) and `arbora/api/domain/finance/read_models.py:323` (cursor binding).
- Receipts: `arbora/api/domain/finance/receipts.py:1` holds `claim_receipt` over the engine `FinanceReceipt` machine.
- Schedule body: `arbora/finance/loop_body.py:60` (`FinanceLoopBody`) and `arbora/finance/schedule_host.py:132` (`EngineFinanceScheduleHost`).
- DCA: `arbora/api/domain/finance/dca.py:198` (`run_dca_due`) and `arbora/api/ops/dca.py:134` (`handle_dca_plans_set`).
- Admission: `arbora/control_plane/admission/run.py:183` (`AdmissionRun`), with `_move` at `arbora/control_plane/admission/run.py:248`.
- Schema context: `arbora/gateway/schema_context_service.py:36` (`get_schema_context`) and `arbora/api/ops/query.py:64` (`handle_schema_context`).
- Compute: `arbora/api/ops/market_compute.py:141` (`_validated`) checks each body against the engine request shape.
- Detail and forecast: `arbora/api/ops/market_detail.py:109` (`handle_market_forecast_sample`) and `arbora/api/ops/market_detail.py:174` (`handle_market_performance`).
- Changes: `arbora/api/ops/finance_changes.py:225` (`operations`) and `arbora/api/domain/finance/changes.py:132` (`refusal_for`).
- Effect path: `arbora/api/invoke/pipeline_authority.py:93` (`_effect`) and `arbora/api/invoke/plan.py:140` (`bind_plan`).
- Imports: `arbora/api/ops/finance_import.py:97` (`handle_import_preview`) and `arbora/api/ops/finance_import.py:156` (`handle_import_commit`).
- Engine codes: `arbora/api/engine_errors.py:1` lists the engine refusal codes that pass through.
- Cross-repo rows: `MEDULLA-FINANCE-PRIMITIVES-R011.4`, `MEDULLA-FINANCE-PRIMITIVES-R011.5`, `MEDULLA-SRC-AUTH-R003.1`, `SCION-GOVERNED-WRITEBACK-R001.1`, `SCION-FINANCE-SOURCES-R004` and `EMERALD-OPS-R005`.
- Existing rows: `ARBORA-OPS-R017.2`, `ARBORA-OPS-R019`, `ARBORA-OPS-R029` and `ARBORA-HOST-R001.2.3`.

## Assumptions

- A-1: Arbora holds no receipt store. Status: resolved-by-fact `arbora/api/domain/finance/receipts.py:1`. Decision: every job claims through the engine machine.
- A-2: The checker reads only codes with an underscore. Status: decided D-1. Decision: `UNAVAILABLE` and `CONFLICT` stay in the row text and leave the `Refuses:` clause.
- A-3: CSV issue codes are result entries, not refusals. Status: resolved-by-fact `arbora/api/ops/finance_import.py:110`. Decision: `Refuses:` of the preview row names only `DIGEST_MISMATCH`.
- A-4: Arbora derives no figure. Status: resolved-by-fact `arbora/api/ops/market_detail.py:174`. Decision: compute rows pass engine answers and codes through unchanged.

## Gap sweep

- crud: ARBORA-DATA-MARKET-R009.6
- consumers: ARBORA-DATA-MARKET-R009.7
- config: ARBORA-DATA-MARKET-R004
- docs: n/a: the quickstart and plan describe the operations, and no new guide is added
- observability: ARBORA-DATA-MARKET-R007.5
- security-privacy: ARBORA-DATA-MARKET-R003.5
- performance: ARBORA-DATA-MARKET-R003.10
- deploy: ARBORA-DATA-MARKET-R003.6
- non-goals: ARBORA-DATA-MARKET-R009.3

## Contradictions

- same-repo: C-1 to C-5
- cross-repo-index: none found; every cited medulla, scion-sdk, emerald-exchange and overstory row resolves in the index
- constitution: none found; Arbora serves each operation from the registry and holds no policy table
- ecosystem-boundaries: none found; venue calls stay in the connector, and the engine computes every figure
- C-1: `ARBORA-DATA-MARKET-R002` named a new `FinanceScheduler`, but its own entry says Arbora adds no scheduler. Resolution: resolved ARBORA-DATA-MARKET-R002; the shape names `FinanceLoopBody`.
- C-2: rows named `arbora/finance/*.py` modules that now live in `arbora/api/domain/finance/`. Resolution: resolved ARBORA-DATA-MARKET-R003.1; every row names the current path.
- C-3: `ARBORA-DATA-MARKET-R003.5` named a new `resolve_finance_authority`, but `_authority` in `arbora/api/ops/finance.py:247` does that work. Resolution: resolved ARBORA-DATA-MARKET-R003.5.
- C-4: `ARBORA-DATA-MARKET-R006` placed the plan operations in `finance.py`, but they live in `arbora/api/ops/dca.py`. Resolution: resolved ARBORA-DATA-MARKET-R006.
- C-5: the change rows placed `_effect` in `pipeline.py` and `audit_event` in `arbora/api/invoke/audit.py`. Resolution: resolved ARBORA-DATA-MARKET-R007.5; the rows name `pipeline_authority.py` and `arbora/security/audit_event.py`.

## Decisions

- D-1: A refusal code without an underscore stays in the row text only. The readiness grammar reads upper-snake codes with an underscore.
- D-2: The preview row lists CSV issue codes as result entries, because the handler returns them and refuses nothing.

## Alternatives

- An Arbora scheduler for finance jobs. Rejected: the Loops lease and the engine schedule already run every loop body.
- An Arbora receipt table. Rejected: the engine receipt machine already gives one claim per key.
- Computing figures in Arbora. Rejected: the engine owns every calculation, so Arbora passes answers through.

## Class key and ledger rows name the real projection module

The market item lives in `arbora/api/domain/finance/read_models.py` as `MarketItem`
(there is no `MarketItemV1` and no `arbora/finance/read_models.py`). The rows
`ARBORA-DATA-MARKET-R009.8` and `ARBORA-DATA-MARKET-R009.9` named the older
spelling; they now name the module and type that exist. `class_key` is added to
the list filter only, because `markets.search` has a closed filter set in
`ARBORA-DATA-MARKET-R003.1`.

## Review

- Author: spec-readiness author agent ARB-A
- Reviewer: spec-readiness reviewer agent ARB-B
- R-1: Open item R007.3. No surface carries a `WalletExecutionEnvelope` today (the name exists only as a test stub). The generic `OpSpec.envelope` split runs in `invoke` for every surface, and `wallet.operate` refuses `UNAVAILABLE` until bound. Closed by: ARBORA-DATA-MARKET-R007.3
- R-2: `ARBORA-DATA-MARKET-R008` said Arbora refuses `FORECAST_ADMISSION_DENIED` for a missing scope. The code holds it only as an engine passthrough code. Closed by: ARBORA-DATA-MARKET-R008
- R-3: `test-spec.md` marked six existing `test_order_confirmation` and Markets journey tests as planned, and left seven missing finance-read tests unmarked. Closed by: ARBORA-DATA-MARKET-R007.3
- R-4: `ARBORA-DATA-MARKET-R004`, `R003.1`, `R003.5`, `R003.6`, `R003.8` and `R003.15` called existing modules new. Closed by: ARBORA-DATA-MARKET-R004
- R-5: Sampled 11 of 41 rows (R001, R001.1, R002, R004, R006, R007.3, R008, R009.5, R009.6, R003.5, R003.9) plus every Refuses code by grep. All codes exist in code or the engine passthrough table, and `ARBORA-DATA-MARKET-R001` names a missing test file as planned. Closed by: ARBORA-DATA-MARKET-R001
