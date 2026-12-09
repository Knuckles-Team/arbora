# ARBORA-CATALOG-PROJECTION — Implementation tasks

Governing [spec](spec.md) and [plan](plan.md). One task per row, producer first. Rows that depend on a downstream contract wait for it; tasks of independent rows run in parallel.

Before a pull request, run `uvx pre-commit run --all-files` at both stages. Follow the repository gate and use local fixtures, never private services.

- [ ] T001 [P] [US1] ARBORA-CATALOG-PROJECTION-R001.1 Projection core model: `arbora/api/domain/catalog_projection.py` with `ProjectionEntry` and `project_namespace`; collision and order rules; no engine import.
- [ ] T002 [P] [US1] ARBORA-CATALOG-PROJECTION-R002 Served namespace listing: `arbora/api/ops/catalog_projection.py` handler and params; live query-time reads; empty-versus-unreachable split; page bounds.
- [ ] T003 [US1] ARBORA-CATALOG-PROJECTION-R001.2 Wiring: register the ops module in `arbora/api/ops/registry_factory.py`; add the `tools` branch to `arbora/console.py::main`; route `GET /api/v1/catalog/projection`.
- [ ] T004 [P] [US1] ARBORA-CATALOG-PROJECTION-R003 Ranked search seam: query search refuses unranked results with `UNAVAILABLE`; engine order and scores pass through; reuse `fleet.catalog.search`.
- [ ] T005 [P] [US2] ARBORA-CATALOG-PROJECTION-R004.2 Authentication: bearer and base URL from the existing identity path and runtime configuration; `HttpTransport` reuse; exit-3 mapping; no new credential store.
- [ ] T006 [US1] ARBORA-CATALOG-PROJECTION-R004.1 Console surface: `arbora/client/tools_cli.py` subcommands, exit-code contract, `--json` envelope, `describe` resolution per kind.
- [ ] T007 [P] [US2] ARBORA-CATALOG-PROJECTION-R005 Invocation seam: `run` through `fleet.call`; idempotency-key header; bounded timeout; result and refusal pass-through; seam audit proves no second path.
- [ ] T008 [P] ARBORA-CATALOG-PROJECTION-R007.1 Budget and node caps: served page bounds reuse; view node cap default 65,536; over-cap refusal, never silent truncation.
- [ ] T009 [P] ARBORA-CATALOG-PROJECTION-R007.2 Cache and TTL discipline: entry and TTL bounds at load; expiry re-reads; no fabricated items; no cross-tenant hits.
- [ ] T010 [US2] ARBORA-CATALOG-PROJECTION-R007.3 Admission and attribution: one invoke pipeline for every interaction; audit EVENT plus RunTrace correlation for invocation; request identity for reads; no second audit path.
- [ ] T011 [US1] ARBORA-CATALOG-PROJECTION-R001 Rollup proof: `tests/api/test_catalog_projection_served.py::test_console_and_http_share_one_projection` (L3) through the real entries.
- [ ] T012 [US2] ARBORA-CATALOG-PROJECTION-R004 Rollup proof: `tests/client/test_tools_cli.py::test_all_four_subcommands_at_the_console_entry` (L2) against a stub transport.
- [ ] T013 ARBORA-CATALOG-PROJECTION-R007 Rollup proof: `tests/api/test_catalog_projection_ops.py::test_bounds_refuse_at_the_served_route` (L2).
- [ ] T014 [US3] ARBORA-CATALOG-PROJECTION-R006 Filesystem view: author the design amendment (mount lifecycle, cache eviction, extended attributes, packaging) and land it as a reviewed plan amendment before any code. Design-gated; blocked on T002, T007, T008, T009, T010.
