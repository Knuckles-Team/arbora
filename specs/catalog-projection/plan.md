# ARBORA-CATALOG-PROJECTION — Implementation plan

Governing spec: [spec.md](spec.md). Rows: [requirements.md](requirements.md).

Component: Catalog projection
Depends-on: ARBORA-FLEET-R018, ARBORA-FLEET-R037, ARBORA-OPS-R009, ARBORA-OPS-R025.1, ARBORA-OPS-R067.3
References: ARBORA-OPS-R052, ARBORA-FLEET-R026.1, ARBORA-FLEET-R029.1

## Summary

This plan serves the rows of `ARBORA-CATALOG-PROJECTION`. It presents the served
fleet catalog as a shell-native namespace. The console `tools` surface reads
through the registry by the existing find and ask operations and invokes through
`fleet.call`; a pure client-side merge gives each served item a stable path. An
optional mounted view presents the same namespace as a read-only filesystem
over the same reads. The family adds no served operation and no route.

## Technical Context

- **Language/Version**: Python 3.14, with a 3.12 floor
- **Primary Dependencies**: the arbora served registry, the Python client transport, the fleet catalog reads
- **Storage**: N/A, because the engine owns every catalog fact
- **Testing**: pytest with one bound test per row, at the proof level the row names
- **Target Platform**: Linux, macOS, Windows for the console surface; hosts with a FUSE runtime for the mounted view
- **Project Type**: console client over served operations
- **Performance Goals**: listings answer within the served page bounds; no target below them is declared
- **Constraints**: one door, one projection core, no second operation, route or invocation path
- **Scale/Scope**: the rows of this spec only

## Constitution Check

- R-I One door, no policy table: pass. Every interaction is a served operation call; the projection decides nothing.
- R-II Every module is reachable from a production caller: pass. R001.2 names the console entry; `arbora/client/catalog_namespace.py` is imported by `arbora/client/tools_cli.py`.
- R-III Public specs and core skills are complete and self-contained: pass. No private reference; capability-based names only.

## Project Structure

```text
specs/catalog-projection/            this family
arbora/client/catalog_namespace.py   projection core (R001.1)
arbora/client/tools_cli.py           console tools surface (R002, R003, R004, R005, R007.1, R008.3, R008.6)
arbora/client/catalog_view.py        mounted view operations layer (R008.1, R008.2, R008.4, R008.5)
arbora/client/catalog_mount.py       FUSE adapter (R008.6)
arbora/client/tool_entry.py          schema-generated tool options (R008.3)
arbora/console.py                    tools branch (R001.2)
tests/api/ tests/client/             proofs (test-spec.md)
```

**Structure decisions:** no new top-level package and no served module; the core
sits beside its only caller in `arbora/client`.

### Architecture

Two layers, one direction of dependency:

1. **Served reads and invocation (existing).** `fleet.catalog.list`, `fleet.catalog.search`, `fleet.prompts.get`, `fleet.resources.read` and `fleet.call`, owned by ARBORA-FLEET and ARBORA-OPS. This spec adds none.
2. **Console client (this family).** `arbora/client/tools_cli.py` calls those operations over `arbora/client/http.py` and projects their items with the pure merge `arbora/client/catalog_namespace.py::project_namespace`. It holds no catalog state and never talks to the engine.

The search path stays with the engine. The served `fleet.catalog.search` orders
a query search by engine ranking and names that ranking on the result; arbora
computes no ranking (ARBORA-FLEET-R037). The console seam refuses a query result
that names no engine ranking instead of passing it through.

## Phase 0: Research

No unknowns. The options behind the decisions below are recorded in
[research.md](research.md).

### Reuse inventory (evidence on `main`)

| Surface | Evidence |
|---|---|
| Single-tool invocation `fleet.call` (ACT, WRITE, `mcp:delegate`, audit EVENT) | `arbora/api/ops/fleet.py` |
| Catalog search and list (`FIND`, READ, `mcp:discover`) and their params `FleetCatalogParams` | `arbora/api/ops/fleet.py` |
| Prompt and resource reads (`fleet.prompts.get`, `fleet.resources.read`) | `arbora/api/ops/fleet.py` |
| One caller-filtered catalog view across kinds | ARBORA-FLEET-R018; `arbora/fleet/multiplexer_ops.py` |
| Engine-ranked search; `tool_ranking_unavailable` refusal | `arbora/fleet/multiplexer_ops.py::_in_engine_order` |
| Console root and subcommand dispatch | `arbora/console.py::main` |
| Python client transport and registry-digest check | `arbora/client/http.py`; `arbora/client/_models.py`; ARBORA-OPS-R025.1 |
| Invoke pipeline entry and request identity | `arbora/api/invoke/pipeline.py::invoke`; ARBORA-OPS-R009.2 |

## Phase 1: Design

### Design

- **Owner**: arbora owns the console surface and its projection core. The engine (medulla) owns catalog facts and ranking, reached only through the served reads ARBORA-FLEET declares.
- **Cohesion**: the core has one job: merge the items of a served catalog page into one namespace with stable paths. The console presents that namespace and nothing else.
- **Dependency direction**: console client → served operations → engine client on the existing path. No client edge reaches the engine.
- **Interface depth**: four console verbs over existing served operations; the core is one pure merge function.
- **Special cases**: an empty visible catalog prints nothing for a scoped caller; an unreachable catalog refuses `UNAVAILABLE`. An unranked query search refuses at the seam. A name collision carries the member in the path. An out-of-bound limit or cursor is a usage error; a page with a continuation names it.
- **State**: the console is stateless. The mounted view holds one census and one listing per member for at most 5 seconds of an injected clock, with the digests bound in that window. No snapshot and no refresh operation.
- **Environment**: Python 3.14 (3.12 floor). Linux, macOS, Windows over HTTPS. The mounted view needs a FUSE runtime and the `fuse` extra.

### Interfaces

**Console grammar.**

```text
arbora tools list     [--json] [--limit N] [--cursor C] [--member S]
arbora tools search   <query> [--json] [--limit N]
arbora tools describe <path> [--json]
arbora tools run      <path> --json '<arguments>' [--timeout S] [--idempotency-key K]
arbora tools exec     [--expect-fingerprint F] <path> [schema options | --json '<arguments>' | --help]
arbora tools mount    <dir>
```

Exit codes: 0 success, 1 served refusal, 2 usage, 3 authentication, 4
unavailable or digest mismatch. `--json` prints the served envelope unchanged
after the digest check.

### Decisions

- **No projection operation.** The listing reads `fleet.catalog.list`; the projection is a client presentation of the served items, so the registry carries no second listing and no second route.
- **No refresh operation.** Listings read the current catalog at query time; the mounted view reuses a listing for a bounded window only.
- **Search stays with the engine.** Arbora computes no ranking. The seam refuses unranked query results instead of passing them through as ranked.
- **Invocation is not duplicated.** The run seam reuses `fleet.call`.
- **Bounds are the served ones.** `limit` and `cursor` validate through `FleetCatalogParams`; the client keeps no copy of a bound.

## Phase 2: Task approach

### Implementation order

1. Projection core and console listing (R001.1, R001.2, R002).
2. Search seam, authentication and describe (R003, R004.2, R004.1), then the run seam (R005).
3. Bounds and attribution (R007.1, R007.3) land with their surfaces.
4. Mounted view: operations layer and lazy loading (R008.1, R008.5), digest-verified content and attributes (R008.2, R008.4), tool commands (R008.3), then the binding and console wiring (R008.6) and the rollup (R008).

Each step lands with its bound test at the level `test-spec.md` names.

## Complexity Tracking

| Deviation | Justification |
|---|---|
| None declared | The family adds one pure core module and one client module; every bound is the served one |

## Build contract

- No new runtime dependency: the console surface reuses `arbora/client/http.py` (httpx already declared) and the existing `arbora` console entry.
- One optional extra, `fuse = ["scion-sdk[fuse]"]`: the SDK owns the binding version. The lock is regenerated with `uv lock`. The binding builds from source against the libfuse 3 headers.
- Build and verification: `uv run pytest tests/api tests/client`, `uv run ruff check .`, `uv run mypy arbora`, and `uvx --from pre-commit==4.6.0 pre-commit run --all-files` at both stages.

## Production caller chain

- List: `arbora tools list` → `arbora/console.py::main` → `arbora/client/tools_cli.py::_list` → `arbora/client/http.py::HttpTransport` → served `fleet.catalog.list` → invoke pipeline → fleet gateway; the page's items → `arbora/client/catalog_namespace.py::project_namespace`.
- Search and describe: `arbora tools search|describe` → `arbora/client/tools_cli.py` → served `fleet.catalog.search`, `fleet.prompts.get` or `fleet.resources.read`.
- Run: `arbora tools run` → transport → `fleet.call` → invoke pipeline → fleet gateway. No second path.
- Mount: `arbora tools mount` → `arbora/client/tools_cli.py::_mount` → `arbora/client/catalog_mount.py::serve_mount` → `arbora/client/catalog_view.py::CatalogView` → the served reads above. A tool file → `arbora tools exec` → `fleet.call`.

## Cross-repo seams

None. This family consumes served operations whose engine bindings ARBORA-FLEET and ARBORA-OPS already own.
