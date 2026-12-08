# ARBORA-CATALOG-PROJECTION — Implementation plan

Governing spec: [spec.md](spec.md). Rows: [requirements.md](requirements.md).

Component: Catalog projection
Depends-on: ARBORA-FLEET-R018, ARBORA-FLEET-R037, ARBORA-OPS-R009, ARBORA-OPS-R025.1, ARBORA-OPS-R067.3
References: ARBORA-OPS-R052, ARBORA-FLEET-R026.1, ARBORA-FLEET-R029.1

## Summary

This plan serves the rows of `ARBORA-CATALOG-PROJECTION`. It projects the served
fleet catalog into a shell-native namespace. One projection core merges the
caller-visible catalog reads. Two thin adapters present that core: the console
`tools` surface now, a read-only filesystem view later. The design is CLI-first.
The console surface ships cross-platform with zero kernel surface. The
filesystem view is additive and design-gated.

## Technical Context

- **Language/Version**: Python 3.14, with a 3.12 floor
- **Primary Dependencies**: the arbora served registry, the Python client transport, the fleet catalog reads
- **Storage**: N/A, because the engine owns every catalog fact
- **Testing**: pytest with one bound test per row, at the proof level the row names
- **Target Platform**: Linux, macOS, Windows for the console surface; Linux FUSE3 for the later view slice
- **Project Type**: service and console client
- **Performance Goals**: listings answer within the served page bounds; the bounded cache of R007.2 keeps repeated listings off the engine; no target below the served bounds is declared
- **Constraints**: one door, one projection core, no second invocation path
- **Scale/Scope**: the rows of this spec only

## Constitution Check

- R-I One door, no policy table: pass. Every interaction serves through the registry; the projection decides nothing.
- R-II Every module is reachable from a production caller: pass. R001.2 names the console entry and the registry registration; both adapters import the client transport, and the served ops module joins `registry_factory.py`.
- R-III Public specs and core skills are complete and self-contained: pass. No private reference; no comparison framing; capability-based names only.

## Project Structure

**Directories in this change (documentation only; code lands with the rows):**

```text
specs/catalog-projection/            this family (spec, plan, requirements, tasks, test-spec,
                                     quickstart, research, data-model, checklists)
arbora/api/domain/catalog_projection.py   planned: projection core (R001.1)
arbora/api/ops/catalog_projection.py      planned: served listing op (R002, R001.2)
arbora/client/tools_cli.py                 planned: console tools surface (R004)
arbora/console.py                           change: tools branch (R001.2)
arbora/api/ops/registry_factory.py           change: module tuple (R001.2)
tests/api/ tests/client/ tests/fs_view/       planned proofs (test-spec.md)
```

**Structure decisions:** no new top-level package; the core sits in the existing
`arbora/api/domain` tree and the ops module in `arbora/api/ops`, so the unit
layers of the coupling gate are unchanged.

### Architecture

Three layers, one direction of dependency:

1. **Served reads (existing).** The fleet catalog operations, the intent tools, and the single-tool invocation operation. Owned by ARBORA-FLEET and ARBORA-OPS. This spec adds none of them.
2. **Projection core (new, served).** `catalog.projection.list` composes the existing served reads into one namespace. The core module `arbora/api/domain/catalog_projection.py` is a pure merge: stable paths, collision rule, total order. It imports no engine client. The served handler composes reads through `invoke_registered`, the pattern already used at `arbora/api/ops/ecosystem.py:112`.
3. **Adapters (thin).** The console surface `arbora/client/tools_cli.py` is an HTTP client over the served operations. The filesystem view, when its amendment lands, reads the same served operations. Neither adapter holds catalog state, and neither talks to the engine.

The search path stays with the engine. The served `fleet.catalog.search` already
orders results by engine ranking; arbora computes no ranking
(ARBORA-FLEET-R037). The projection seam adds one predicate: a query search
whose result carries no ranking refuses instead of passing through
(`arbora/fleet/multiplexer_ops.py:822` already refuses a ranking failure with
`UNAVAILABLE`).

## Phase 0: Research

No unknowns. The design research behind the decisions below is recorded in
[research.md](research.md): the options considered for shell-native catalog
access, the search backing, and the platform sequencing.

### Reuse inventory (evidence on `main`)

| Surface | Evidence |
|---|---|
| Operation declaration types (`Verb`, `Effect`, `OpSpec`) | `arbora/api/registry/spec.py:12`, `:29`, `:160` |
| Single-tool invocation `fleet.call` (ACT, WRITE, `mcp:delegate`, audit EVENT, `POST /api/v1/fleet/call`) | `arbora/api/ops/fleet.py:638` |
| Catalog search/list (`FIND`, READ, `mcp:discover`, `GET /api/v1/fleet/catalog`) | `arbora/api/ops/fleet.py:652` |
| Tool load/unload/pin (`MANAGE`, WRITE, MCP surface) | `arbora/api/ops/fleet.py:673` |
| Catalog refresh (`fleet:control`) | `arbora/api/ops/fleet.py:715` |
| Prompt and resource namespace families (`fleet.prompts.*`, `fleet.resources.*`) | `arbora/api/ops/fleet.py:740` |
| Server and per-server tool paging (`fleet.servers`, `fleet.tools`) | `arbora/api/ops/fleet.py:799`, `:810` |
| Catalog status reads (`fleet.pins.list`, `fleet.status`, convergence, connections) | `arbora/api/ops/fleet.py:727`, `:867`, `:843`, `:856` |
| Asset catalog reads (`catalog.assets.browse/search/get`, engine `CatalogRead`) | `arbora/api/ops/catalog.py:208` |
| One caller-filtered catalog view across kinds (tools, prompts, resources, skills) | ARBORA-FLEET-R018; `arbora/fleet/multiplexer_ops.py:840` |
| Engine-ranked search; no arbora ranking; `tool_ranking_unavailable` refusal | `arbora/fleet/multiplexer_ops.py:822`, `:830` |
| Hosted alias map (`find_tools` → `fleet.catalog.search`, and three more) | `arbora/mcp_server/registration.py:30` |
| Console root and existing subcommand dispatch (`arbora token`, `arbora skills export`, …) | `arbora/console.py:43`; `pyproject.toml:168` |
| Existing token path (`arbora token` → client enrollment) | `arbora/identity_cli.py:59` |
| Python client transport (bearer, `POST /api/v1/ops/<op_id>`, typed `OperationError`) | `arbora/client/http.py:34`, `:22` |
| Client invocation with registry-digest check | `arbora/client/invoke.py:17`; ARBORA-OPS-R025.1 |
| Invoke pipeline entry | `arbora/api/invoke/pipeline.py:1021`; ARBORA-OPS-R009.2 (request identity) |
| RunTrace node label and trace ontology | `arbora/observability/trace_ontology.py:32` |
| Schema fingerprint of a served schema | `arbora/fleet/catalog_items.py:461` |
| Browser catalog projection (prior art for a catalog projection; browser consumer) | `arbora/gateway/enhanced_catalog_api.py:1` |
| Page-bound and context-budget parameters | `arbora/api/ops/fleet.py:52`; ARBORA-FLEET-R026.1 |

## Phase 1: Design

### Design

- **Owner**: arbora owns the projection core, the served listing, and the console surface. The engine (medulla) owns catalog facts and ranking, reached only through the served reads ARBORA-FLEET declares. A parallel workstream owns programmatic composition; this family maps the seam only.
- **Cohesion**: the projection core has one job: merge caller-visible served reads into one namespace with stable paths. Adapters present that namespace and nothing else. The core holds no presentation and no transport knowledge.
- **Dependency direction**: console client → served operations → projection core → composed served reads → engine client on the existing path. The filesystem view adapter reads served operations only. No adapter edge reaches the engine, and no adapter imports the other.
- **Interface depth**: one served operation and four console verbs sit behind the existing HTTP transport; the core is one pure merge function over served reads. Call sites: `arbora/api/ops/catalog_projection.py` and `arbora/client/tools_cli.py`.
- **Special cases**: an empty visible catalog answers empty for a scoped caller; an unreachable catalog refuses `UNAVAILABLE`. An unranked query search refuses at the seam. A name collision carries the member in the path. An over-cap listing refuses; truncation is flagged. The view refuses every write with `EROFS`.
- **State**: stateless by construction. No catalog copy, no snapshot, no refresh lifecycle. The bounded cache of R007.2 is transient and per-member; durable records are the pipeline's audit and RunTrace writes only.
- **Environment**: Python 3.14 (3.12 floor). Linux, macOS, Windows for the console surface over HTTPS. Linux FUSE3 for the design-gated view slice. Served operations run where arbora serves today.

### Interfaces

**Served operation.** `catalog.projection.list`: Verb FIND, Effect READ, scope
`mcp:discover`, surfaces MCP and HTTP, `GET /api/v1/catalog/projection`. Params
and result shapes mirror the served page bounds of R002. The result carries
`ProjectionEntry` rows: `path`, `member`, `kind`, `name`, `schema_fingerprint`.

**Console grammar.**

```text
arbora tools list     [--json] [--limit N] [--member S]
arbora tools search   <query> [--json] [--limit N]
arbora tools describe <path> [--json]
arbora tools run      <path> --json '<arguments>' [--timeout S] [--idempotency-key K]
```

Exit codes: 0 success, 1 served refusal, 2 usage, 3 authentication, 4
unavailable or digest mismatch. `--json` prints the served envelope unchanged
after the digest check.

**Filesystem view (design-gated).** Directory per member and kind; one
executable file per tool with its schema as a comment header; file digest equals
the schema fingerprint; `EROFS` on every write; execution routes to the served
invocation operation. The amendment specifies mount lifecycle, cache eviction,
extended attributes, and packaging.

### Decisions

- **CLI-first, view additive.** The console surface ships first: cross-platform, zero kernel surface, thin over existing served operations. The filesystem view is a later slice with live listings, strictly additive.
- **One projection core, two adapters.** Namespace, live listing, search, and invocation live once in the served core. Adapters present; they never hold catalog state.
- **No refresh lifecycle.** Listings read the current catalog at query time. A mount or snapshot refresh concept is rejected by contract; the view's `readdir` is live by construction.
- **Search stays with the engine.** Arbora computes no ranking. The seam refuses unranked query results instead of passing them through as ranked.
- **Invocation is not duplicated.** The run seam reuses `fleet.call`. A parallel workstream owns programmatic composition; this family maps the seam and couples no row to it.
- **Design-gated view.** R006 fixes contract and bounds only. Implementation design lands in a reviewed amendment before code.

### Cross-workstream seam

A parallel workstream specifies programmatic tool composition and an execution
operation; no row of it exists on the default branch. The seam rule: when that
workstream lands, composition invokes served operations through its own
admission, governance, and RunTrace path, and this family's run seam stays the
single-tool path over `fleet.call`. The two paths share the pipeline; neither
wraps the other. No row of this spec depends on, cites, or waits for a row of
that workstream.

## Phase 2: Task approach

### Implementation order

1. Projection core and served listing (R001.1, R002, R001.2) — producer first.
2. Search seam and console surface (R003, R004.2, R004.1), then the run seam (R005).
3. Bounds and attribution (R007.1, R007.2, R007.3) land with their surfaces, not after.
4. The filesystem view slice starts only when its reviewed amendment exists (R006, task T014). No view code precedes the amendment.

Each step lands with its bound test at the level `test-spec.md` names.

## Complexity Tracking

| Deviation | Justification |
|---|---|
| None declared | The family adds one served read op, one pure core module, and one client module; every bounded behavior (caps, cache, TTL) is a declared row with a refusal, not an implicit limit |

## Build contract

- No new runtime dependency: the console surface reuses `arbora/client/http.py` (httpx already declared) and the existing `arbora` console entry (`pyproject.toml:168`).
- The new modules ship in the `arbora` wheel through the existing package inclusion; the wheel-boot gate (`scripts/wheel_boot_check.py`) covers the tracked files.
- Build and verification: `uv run pytest tests/api tests/client`, `uv run ruff check .`, `uv run mypy arbora`, and `uvx --from pre-commit==4.6.0 pre-commit run --all-files` at both stages.
- The design-gated view adds no build artifact in this slice; its amendment states its own.

## Production caller chain

- Served: `GET /api/v1/catalog/projection` or MCP `find` → `arbora/api/http/routes.py::make_endpoint` → `arbora/api/invoke/pipeline.py::invoke` → `arbora/api/ops/catalog_projection.py::handle_catalog_projection_list` → composed served reads through `invoke_registered` (the pattern at `arbora/api/ops/ecosystem.py:112`) → `arbora/api/domain/catalog_projection.py::project_namespace`.
- Console: `arbora` (pyproject entry) → `arbora/console.py::main` (line 43) `tools` branch → `arbora/client/tools_cli.py::main` → `arbora/client/http.py::HttpTransport` → served operations.
- Run: `arbora tools run` → transport → `fleet.call` (`arbora/api/ops/fleet.py:638`) → invoke pipeline → fleet gateway. No second path.
- View (later): the view process reads the same served operations; every interaction is a served call, so admission and audit cover it unchanged.

## Cross-repo seams

None. This family adds no new cross-repo contract: it consumes served operations whose engine bindings ARBORA-FLEET and ARBORA-OPS already own, and the parallel composition workstream lives in this repository.
