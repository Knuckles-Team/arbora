# ARBORA-MCP-RESOURCES — Research

Governing plan: [plan.md](plan.md). Phase 0 lists no open unknowns. This file holds the readiness record.

## Grounding

- Gate: `arbora/api/domain/fleet/mcp_resource_reconciliation.py:75` (`gate_mcp_resource_publication`) and the guard at `arbora/api/domain/fleet/mcp_resource_reconciliation.py:142` (`require_reconciled_for_swap`).
- Model: `arbora/api/domain/fleet/mcp_resource_reconciliation.py:35` (`ReconciliationReceipt`) and `:50` (`PublicationGateResult`); the engine conversion is `receipt_from_engine` at `:123`.
- Entry point: `arbora/fleet/onboarding.py:1057` (`refresh_serving_catalog`) calls `refresh_engine_catalog` at `arbora/fleet/multiplexer.py:757`.
- Publish step: `arbora/fleet/multiplexer.py:739` (`_publish_reconciled`) calls `publish_from_engine`, which reaches `arbora/api/domain/fleet/catalog_reader.py:426` (`publish_generation`).
- Receipt fetch: `arbora/api/domain/fleet/catalog_reader.py:457` (`fetch_receipt`) refuses with a pin-lag error when the engine adapter lacks the method.
- Config: `arbora/api/domain/fleet/catalog_reader.py:264` names `ARBORA_MCP_RESOURCES_RECEIPT_MAX_AGE_MS`, default 300000, bounds 1000 to 3600000.
- Second consumer: `arbora/fleet/agent_surface.py:68` gates the served agent surface, row `ARBORA-DEPLOY-POLICY-R006`.
- Docs: `docs/status.md:37` and `docs/fleet.md:36` cite the unreconciled status.
- Store: none; `arbora/api/domain/fleet/catalog_reader.py:426` keeps the published generation in memory.
- Existing rows: `ARBORA-FLEET-R051.1`, `ARBORA-FLEET-R051.2`, `ARBORA-DEPLOY-POLICY-R006`.
- Cross-repo row: `MEDULLA-TYPED-PACKS-R814.1` serves the tenant reconciliation receipt that `fetch_receipt` reads.

## Assumptions

- A-1: The engine is the only receipt issuer. Status: resolved-by-fact `arbora/api/domain/fleet/mcp_resource_reconciliation.py:123`. Decision: arbora converts the engine receipt and issues none.
- A-2: The gate status has no upper-snake code. Status: decided D-1. Decision: every row of this spec states `Refuses: none.`, and the prose names the status.
- A-3: A pinned engine may lack the receipt method. Status: decided D-3. Decision: the reload logs the pin lag and leaves the generation unpublished.

## Gap sweep

- crud: n/a: the gate reads a receipt and stores nothing
- consumers: ARBORA-MCP-RESOURCES-R003.2
- config: ARBORA-MCP-RESOURCES-R003.2
- docs: ARBORA-MCP-RESOURCES-R004
- observability: n/a: the reload logs each refusal, and the row adds no metric or trace event
- security-privacy: ARBORA-MCP-RESOURCES-R002
- performance: n/a: the gate compares five fields once per reload
- deploy: n/a: the gate ships in the existing service with no new unit
- non-goals: n/a: arbora issues no receipt and does not reconcile the four families itself

## Contradictions

- same-repo: C-1, C-3
- cross-repo-index: C-2
- constitution: none found; arbora fabricates no receipt and claims no convergence
- ecosystem-boundaries: none found; the engine owns the receipt and arbora owns the swap
- C-1: `ARBORA-MCP-RESOURCES-R001.1` and `ARBORA-MCP-RESOURCES-R003.1` said no catalog code calls the guard, but `publish_generation` calls it. Resolution: resolved ARBORA-MCP-RESOURCES-R003.1.
- C-2: `ARBORA-MCP-RESOURCES-R002` names an ingest spec as the producer, but `MEDULLA-TYPED-PACKS-R814.1` serves the receipt. Resolution: decided D-2.
- C-3: `ARBORA-MCP-RESOURCES-R003` lets only a reconciled result swap the generation. Under pin lag the multiplexer still serves the read (`arbora/fleet/multiplexer.py:754`). Resolution: decided D-3.

## Decisions

- D-1: A Refuses clause names only upper-snake codes. The gate status `reingestion-unreconciled` stays in the row prose.
- D-2: `MEDULLA-TYPED-PACKS-R814.1` is the producing row: it serves the tenant receipt with the four families (index entry present). The old ingest ID `MEDULLA-REPO-INGEST-001` is not in the index and is replaced everywhere.
- D-3: The active generation is the published generation of the reader. Serving an unpublished read under pin lag is logged, and the published generation stays unchanged.
- D-4: The stale paragraph of the fleet docs is a docs defect for the owner. The row test checks only the literal status, so the row stays true.

## Alternatives

- Arbora issues its own receipt after a local reconcile. Rejected: a local receipt cannot prove the engine committed the four families.
- Clamp an out-of-range receipt age setting. Rejected: the code refuses an out-of-range value instead.
- Generate the status docs from the gate. Rejected: the docs stay hand-written, and the test checks them.

## Review

- Author: spec-readiness author agent ARB-B
- Reviewer: spec-readiness reviewer agent ARB-B-REV
- R-1: R002, spec.md, plan.md and tasks.md cited MEDULLA-REPO-INGEST-001, which is absent from the cross-repo index, and ingestion is not the receipt provider. MEDULLA-TYPED-PACKS-R814.1 is indexed and serves the receipt with the same five fields. Closed by: ARBORA-MCP-RESOURCES-R002 | decided D-2
- R-2: R003.2 said the reload outcome carries the typed result, but publish_generation raises and refresh_serving_catalog logs it (onboarding.py:1071). Closed by: ARBORA-MCP-RESOURCES-R003.2 | decided D-3
- R-3: docs/fleet.md:34 still says the engine lacks the receipt operation, which is stale after R814.1 and publish_from_engine. The docs sit outside this directory. Closed by: ARBORA-MCP-RESOURCES-R004 | decided D-4
- R-4: Checked gate, guard, receipt_from_engine, publish_generation, fetch_receipt and the max-age bounds at the cited lines. All real. Closed by: ARBORA-MCP-RESOURCES-R001.1 | decided D-1
