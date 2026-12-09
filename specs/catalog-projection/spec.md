# ARBORA-CATALOG-PROJECTION — Shell-native catalog projection over served operations

**Spec ID:** ARBORA-CATALOG-PROJECTION

**Owner:** arbora

Component: Catalog projection
Part: arbora.catalog.projection — Shell-native catalog projection

This specification defines architecture and acceptance; it does not establish deployment or completed acceptance.
**Scope IDs:** ARBORA-CATALOG-PROJECTION-R001, ARBORA-CATALOG-PROJECTION-R001.1, ARBORA-CATALOG-PROJECTION-R001.2, ARBORA-CATALOG-PROJECTION-R002, ARBORA-CATALOG-PROJECTION-R003, ARBORA-CATALOG-PROJECTION-R004, ARBORA-CATALOG-PROJECTION-R004.1, ARBORA-CATALOG-PROJECTION-R004.2, ARBORA-CATALOG-PROJECTION-R005, ARBORA-CATALOG-PROJECTION-R006, ARBORA-CATALOG-PROJECTION-R007, ARBORA-CATALOG-PROJECTION-R007.1, ARBORA-CATALOG-PROJECTION-R007.2, ARBORA-CATALOG-PROJECTION-R007.3.

## Outcome

A shell user or a script discovers, describes, and invokes the served fleet catalog
through one governed surface. The listing is a live namespace projection of the
catalog arbora serves at query time. Search is ranked by the engine, never by
substring position alone. Invocation runs through the same admission, governance,
and audit path as every other served operation. The console surface is a thin
HTTP client and is cross-platform, Windows included. It adds no kernel surface.
A read-only filesystem view is a design-gated later slice over the same
projection core. Both adapters stay thin; the projection core stays one.

## Non-goals

- No second catalog. Arbora holds no catalog copy, index, snapshot, or fact store here.
- No new invocation path. `run` reuses the served single-tool invocation operation.
- No programmatic composition. A parallel workstream owns that capability; this family maps the seam only.
- No mount, snapshot, or refresh lifecycle. Listings are current at query time.
- No filesystem view in this slice. Its implementation design lands in a later plan amendment.

## Why a new spec

Search recorded in this repository on 2026-12-08 (`git grep -n` over `specs/` and `arbora/`):
`fleet-catalog-and-tools` (ARBORA-FLEET) owns the fleet catalog operations, the
intent tools, and catalog reload. `hosted-api-operations` (ARBORA-OPS) owns the
operation registry, the Python invocation boundary, and the drift gates.
`data-and-market-projections` owns schema projections, a different domain. No
spec owns a namespace projection of the served catalog for shell-native
consumers, a console `tools` surface, or a filesystem projection view. This
spec owns those three surfaces and reuses every operation it names. A parallel
workstream specifies programmatic tool composition; no row of it exists on the
default branch, so this spec couples no row to it.

## User stories and acceptance

### User Story 1 - Find and describe a tool from the shell (Priority: P1)

A user lists the live namespace, searches by capability, and reads one tool's schema without leaving the shell.

**Given** an authenticated caller with `mcp:discover`, **When** it runs `arbora tools search`, `arbora tools list`, or `arbora tools describe <path>`, **Then** the output carries only authorized items, ranked results carry the engine order, and a listing taken after a catalog change reflects that change with no refresh step.

### User Story 2 - Run one tool under the same governance (Priority: P1)

A user invokes one catalog tool and gets the served result or the served refusal.

**Given** an authenticated caller with `mcp:delegate`, **When** it runs `arbora tools run <path> --json '<arguments>'`, **Then** the call enters through the served invocation operation, the result passes through unchanged, a refusal prints its typed code, and the interaction is attributable through the run-trace correlation of the invoke pipeline.

### User Story 3 - A filesystem consumer lists live (Priority: P3, design-gated)

A filesystem view shows the same namespace as directories and tool files.

**Given** the design-gated view slice lands, **When** a consumer lists a directory, **Then** the listing reads the current catalog at query time with no remount semantics, and executing a projected tool file calls the served invocation operation as its only effect path.

## Edge Cases

- A caller whose scope admits discovery but whose visible catalog is empty gets a valid empty listing. An unreachable catalog refuses `UNAVAILABLE` and never answers empty.
- Search with a query but no engine ranking refuses `UNAVAILABLE` naming the missing ranker. It never returns an unranked list as if ranked.
- A name collision across members resolves by the member prefix. One raw name never maps to two namespace entries.
- A listing beyond its page bound refuses with a typed refusal. Truncation, when a result shape carries it, is explicit and flagged.
- An invocation refusal prints the served code and details. The client never retries on its own.
- The filesystem view, when it lands, refuses every write with `EROFS` and holds no invocation ABI of its own.

## Assumptions

- The engine owns catalog facts and ranking. Arbora serves and projects; it decides nothing here.
- The served fleet catalog operations and the single-tool invocation operation exist as ARBORA-FLEET declares them.
- The console client is pure Python over HTTPS. It makes no platform-specific call on any supported platform.

## Functional contract

The family delivers a projection core, one served namespace listing operation, a ranked search contract, the `arbora tools list|search|describe|run` console surface, the single-tool invocation seam, and declared bounds. The filesystem view row is design-gated: it fixes contract and bounds, not implementation. Every interaction enters through the served invoke pipeline. No interaction reads the engine directly. Acceptance evidence lands per row in `test-spec.md` and `status.json` only when gates pass.
