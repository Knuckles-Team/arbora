# ARBORA-CATALOG-PROJECTION — Shell-native catalog projection over served operations

**Spec ID:** ARBORA-CATALOG-PROJECTION

**Owner:** arbora

Component: Catalog projection
Part: arbora.catalog.projection — Shell-native catalog projection

This specification defines architecture and acceptance; it does not establish deployment or completed acceptance.
**Scope IDs:** ARBORA-CATALOG-PROJECTION-R001, ARBORA-CATALOG-PROJECTION-R001.1, ARBORA-CATALOG-PROJECTION-R001.2, ARBORA-CATALOG-PROJECTION-R002, ARBORA-CATALOG-PROJECTION-R003, ARBORA-CATALOG-PROJECTION-R004, ARBORA-CATALOG-PROJECTION-R004.1, ARBORA-CATALOG-PROJECTION-R004.2, ARBORA-CATALOG-PROJECTION-R005, ARBORA-CATALOG-PROJECTION-R007, ARBORA-CATALOG-PROJECTION-R007.1, ARBORA-CATALOG-PROJECTION-R007.3, ARBORA-CATALOG-PROJECTION-R008, ARBORA-CATALOG-PROJECTION-R008.1, ARBORA-CATALOG-PROJECTION-R008.2, ARBORA-CATALOG-PROJECTION-R008.3, ARBORA-CATALOG-PROJECTION-R008.4, ARBORA-CATALOG-PROJECTION-R008.5, ARBORA-CATALOG-PROJECTION-R008.6.

## Outcome

A shell user or a script discovers, describes, and invokes the served fleet catalog
through one governed surface. The listing is a live namespace projection of the
catalog arbora serves at query time. Search is ranked by the engine, never by
substring position alone. Invocation runs through the same admission, governance,
and audit path as every other served operation. The console surface is a thin
HTTP client and is cross-platform, Windows included. It adds no served
operation: it reads through the registry by the existing find and ask
operations and presents their answers as one namespace. Where a FUSE runtime
exists, the same namespace mounts as a read-only filesystem: resources and
skills read as digest-verified files, tools run as commands, and metadata
reads as extended attributes.

## Non-goals

- No second catalog. Arbora holds no catalog copy, index, snapshot, or fact store here.
- No new invocation path. `run` reuses the served single-tool invocation operation.
- No programmatic composition. A parallel workstream owns that capability; this family maps the seam only.
- No snapshot and no refresh operation. Listings are current at query time; the mounted view reuses one listing for at most a bounded window.
- No writable view. Every write to the mounted view refuses read-only.
- No projection operation and no second route. The served catalog reads already answer the listing; the console projects their items.

## Why a new spec

Search recorded in this repository on 2026-12-08 (`git grep -n` over `specs/` and `arbora/`):
`fleet-catalog-and-tools` (ARBORA-FLEET) owns the fleet catalog operations, the
intent tools, and catalog reload. `hosted-api-operations` (ARBORA-OPS) owns the
operation registry, the Python invocation boundary, and the drift gates.
`data-and-market-projections` owns schema projections, a different domain. No
spec owns a namespace projection of the served catalog for shell-native
consumers or a console `tools` surface. This spec owns those surfaces and
reuses every operation it names. A parallel
workstream specifies programmatic tool composition; no row of it exists on the
default branch, so this spec couples no row to it.

## User stories and acceptance

### User Story 1 - Find and describe a tool from the shell (Priority: P1)

A user lists the live namespace, searches by capability, and reads one tool's schema without leaving the shell.

**Given** an authenticated caller with `mcp:discover`, **When** it runs `arbora tools search`, `arbora tools list`, or `arbora tools describe <path>`, **Then** the output carries only authorized items, ranked results carry the engine order, and a listing taken after a catalog change reflects that change with no refresh step.

### User Story 2 - Run one tool under the same governance (Priority: P1)

A user invokes one catalog tool and gets the served result or the served refusal.

**Given** an authenticated caller with `mcp:delegate`, **When** it runs `arbora tools run <path> --json '<arguments>'`, **Then** the call enters through the served invocation operation, the result passes through unchanged, a refusal prints its typed code, and the interaction is attributable through the run-trace correlation of the invoke pipeline.

### User Story 3 - Browse and run the catalog as files (Priority: P2)

A user mounts the catalog and uses `ls`, `cat`, `grep` and extended attributes on it, and runs a tool file as a command.

**Given** an authenticated caller on a host with a FUSE runtime, **When** it runs `arbora tools mount <dir>`, **Then** the directory lists `<member>/<kind>/<name>`, a resource or skill file reads the served text under a digest check, a tool file runs through `fleet.call` with options generated from its schema, and one slow member never blocks the others.

## Edge Cases

- A caller whose scope admits discovery but whose visible catalog is empty gets a valid empty listing. An unreachable catalog refuses `UNAVAILABLE` and never answers empty.
- Search with a query but no engine ranking refuses `UNAVAILABLE` naming the missing ranker. It never returns an unranked list as if ranked.
- A name collision across members resolves by the member prefix. One raw name never maps to two namespace entries.
- A listing limit outside the served page bound is a usage error. A listing with more items than one page names its continuation cursor; it is never silently truncated.
- An invocation refusal prints the served code and details. The client never retries on its own.
- A mounted file whose served bytes change within one listing window refuses `EIO`. It never serves bytes that disagree with its digest attribute.
- A slow or unreachable member blocks only its own directory. Other members list and read while it waits.
- A host without the FUSE binding refuses `mount` with `FUSE_UNAVAILABLE`. Every other subcommand works.

## Assumptions

- The engine owns catalog facts and ranking. Arbora serves and projects; it decides nothing here.
- The served fleet catalog operations and the single-tool invocation operation exist as ARBORA-FLEET declares them.
- The console client is pure Python over HTTPS. The mounted view is the one platform-dependent surface; it needs a FUSE runtime and the optional binding.

## Functional contract

The family delivers a client-side projection core over the served catalog reads, a ranked search contract, the `arbora tools list|search|describe|run` console surface, the single-tool invocation seam, the reuse of the served page bounds, and the mounted read-only view over the same served reads. It adds no served operation. Every interaction enters through the served invoke pipeline. No interaction reads the engine directly. Each row's state is computed from its bound tests and trailers.
