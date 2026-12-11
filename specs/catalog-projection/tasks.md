# ARBORA-CATALOG-PROJECTION — Implementation tasks

Governing [spec](spec.md) and [plan](plan.md). One task per row, producer first. Rows that depend on a downstream contract wait for it; tasks of independent rows run in parallel.

Before a pull request, run `uvx pre-commit run --all-files` at both stages. Follow the repository gate and use local fixtures, never private services.

- [ ] T001 [P] [US1] ARBORA-CATALOG-PROJECTION-R001.1 Projection core model: `arbora/client/catalog_namespace.py` with `ProjectionEntry` and `project_namespace`; collision and order rules; no engine import.
- [ ] T002 [P] [US1] ARBORA-CATALOG-PROJECTION-R002 Live listing: `arbora tools list` reads the served `fleet.catalog.list` page at query time; empty-versus-unreachable split; served params model for the bounds.
- [ ] T003 [US1] ARBORA-CATALOG-PROJECTION-R001.2 Wiring: the `tools` branch of `arbora/console.py::main` reaches `arbora/client/tools_cli.py`; the registry carries no projection operation or route.
- [ ] T004 [P] [US1] ARBORA-CATALOG-PROJECTION-R003 Ranked search seam: query search refuses unranked results with `UNAVAILABLE`; engine order and scores pass through; reuse `fleet.catalog.search`.
- [ ] T005 [P] [US2] ARBORA-CATALOG-PROJECTION-R004.2 Authentication: bearer and base URL from the existing identity path and runtime configuration; `HttpTransport` reuse; exit-3 mapping; no new credential store.
- [ ] T006 [US1] ARBORA-CATALOG-PROJECTION-R004.1 Console surface: `arbora/client/tools_cli.py` subcommands, exit-code contract, `--json` envelope, `describe` resolution per kind.
- [ ] T007 [P] [US2] ARBORA-CATALOG-PROJECTION-R005 Invocation seam: `run` through `fleet.call`; idempotency-key header; bounded timeout; result and refusal pass-through; seam audit proves no second path.
- [ ] T008 [P] ARBORA-CATALOG-PROJECTION-R007.1 Page bounds and explicit continuation: limit and cursor validate through `FleetCatalogParams`; a page with `next_cursor` prints its continuation; `--cursor` reads the next page.
- [ ] T010 [US2] ARBORA-CATALOG-PROJECTION-R007.3 Admission and attribution: one invoke pipeline for every interaction; audit EVENT plus RunTrace correlation for invocation; request identity for reads; no second audit path.
- [ ] T011 [US1] ARBORA-CATALOG-PROJECTION-R001 Rollup proof: `tests/api/test_catalog_projection_served.py::test_console_and_http_share_one_projection` (L3) through the real entries.
- [ ] T012 [US2] ARBORA-CATALOG-PROJECTION-R004 Rollup proof: `tests/client/test_tools_cli.py::test_all_four_subcommands_at_the_console_entry` (L2) against a stub transport.
- [ ] T013 ARBORA-CATALOG-PROJECTION-R007 Rollup proof: `tests/api/test_catalog_projection_ops.py::test_bounds_refuse_at_the_served_route` (L2).
- [x] T014 [P] [US3] ARBORA-CATALOG-PROJECTION-R008.1 View operations layer: `arbora/client/catalog_view.py::CatalogView` with `lookup`, `stat`, `readdir`, `read`, `getxattr`, `listxattr` over an injected served invoke and clock; escaped `<member>/<kind>/<name>` layout; errno refusals and node caps.
- [x] T015 [US3] ARBORA-CATALOG-PROJECTION-R008.2 Digest-verified content: resource, skill and prompt reads through the served reads; `sha256` bound per listing window; `EIO` on a mismatch.
- [x] T016 [P] [US3] ARBORA-CATALOG-PROJECTION-R008.3 Tools as commands: launcher file; `arbora tools exec` with schema-generated options, `--help` and `--json`; fingerprint check; `fleet.call` only through the shared `_call_tool`.
- [x] T017 [US3] ARBORA-CATALOG-PROJECTION-R008.4 Extended attributes: member, kind, effect, digest and schema fingerprint; `effect_of` registry lookup; `ENODATA` for an absent attribute.
- [x] T018 [US3] ARBORA-CATALOG-PROJECTION-R008.5 Lazy per-member loading: census-only root, per-member locks, bounded listing window; hanging-member proof.
- [x] T019 [US3] ARBORA-CATALOG-PROJECTION-R008.6 Binding and wiring: `arbora/client/catalog_mount.py` adapter, `mount` subcommand with an injected binding, the `fuse` extra over `scion-sdk[fuse]`, relocked.
- [x] T020 [US3] ARBORA-CATALOG-PROJECTION-R008 Rollup proof: `tests/client/test_catalog_mount.py::test_the_mount_entry_serves_the_view_over_served_reads` (L2) at the console entry.
