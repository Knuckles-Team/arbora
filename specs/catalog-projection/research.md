# ARBORA-CATALOG-PROJECTION — Research

Design research behind the plan decisions. This record is capability-based:
it names no external system and no comparator.

## Question

How should a shell user or script discover, describe, and invoke the served
catalog with the same authority and audit as every served operation, on every
platform arbora serves?

## Options considered

1. **Console surface over served operations.** A thin cross-platform client
   under the existing console root, calling the served catalog reads and the
   served invocation operation. Cost: presentation work only. Risk: none new —
   the served operations already enforce admission, governance, and audit.
2. **Filesystem projection view.** A read-only mount presenting the same
   namespace as directories and tool files. Benefit: `ls`, `grep`, and shell
   pipelines work natively. Cost: a platform-dependent runtime and mount
   lifecycle decisions. Risk: platform friction varies by operating system.
3. **Both, sequenced.** Option 1 first, option 2 as a design-gated later slice
   over one shared projection core. Benefit: the shell-native benefit lands
   everywhere immediately; the view inherits a proven core and adds only
   presentation on the platform where it is native.

## Decision

Option 1. The console surface is the delivery: it reads through the registry by
the existing find and ask operations, with no projection operation of its own.
Option 2 has no named decision and no row; its open questions stay below.

## Sub-decisions

- **Listing freshness.** Read the current catalog at query time. A snapshot or
  refresh lifecycle was rejected: it adds a staleness window and a user action
  for no benefit when the served reads are live.
- **Search backing.** The engine ranks; arbora projects. A local text-matching
  fallback was rejected: it would silently downgrade result quality and hide a
  ranking outage. The seam refuses unranked query results instead.
- **Invocation path.** Reuse the served single-tool invocation operation. A
  client-side or view-side invocation ABI was rejected: it would duplicate the
  admission, governance, and audit path this family exists to preserve.
- **Namespace stability.** Paths carry the member, kind, and name; collisions
  resolve by the member. A flat name space was rejected: two members serving one
  raw name would be ambiguous, and ambiguity at invocation time is a safety bug.
- **No projection operation.** A served `catalog.projection.list` was rejected:
  it was the served catalog list plus a path field, a second listing and a
  second route over the same reads. The client projects the served items.
- **Platform coverage.** The console surface ships on every platform because
  it is pure Python over HTTPS.

## Non-goal: a filesystem view

A filesystem view of the same namespace (option 2) is not specified. Before any
row can specify it, these questions need a named decision:

- Mount lifecycle: who mounts, unmounts and supervises the view, and on which
  platforms a native mount mechanism exists.
- Live listings: every directory listing must read the served catalog at query
  time; whether any cache is allowed, with what bound, TTL and eviction, and how
  it stays per tenant.
- Node cap: the bound on entries one view lists, and the typed refusal beyond it.
- Tool files: how a tool projects as a file (schema as a comment header, content
  digest equal to the schema fingerprint) and how executing it calls the served
  invocation operation as its only effect path; every write refuses read-only.
- Extended attributes and packaging of the view runtime.

## Grounding

- Console entry: `pyproject.toml:168` maps `arbora` to `arbora.console:main`; `arbora/console.py:43` (`_run_tools`) hands `tools` to `arbora/client/tools_cli.py:536` (`main`).
- Projection core: `arbora/client/catalog_namespace.py:66` (`project_namespace`) and `arbora/client/catalog_namespace.py:27` (`ProjectionEntry`).
- Listing: `arbora/client/tools_cli.py:346` (`_list`) reads `fleet.catalog.list`; `arbora/client/tools_cli.py:372` prints the continuation.
- Search seam: `arbora/client/tools_cli.py:273` (`_require_engine_ranking`); the served ranking is `arbora/fleet/multiplexer_ops.py:804` (`_in_engine_order`).
- Describe and run: `arbora/client/tools_cli.py:461` (`_describe`) and `arbora/client/tools_cli.py:499` (`_run`).
- Identity: `arbora/client/tools_cli.py:215` (`_identity`) reads `ARBORA_URL` and `ARBORA_TOKEN`; `arbora/identity_cli.py:59` is the enrollment command.
- Digest check: `arbora/client/tools_cli.py:236` (`_invoke`) refuses an envelope of another registry.
- Transport: `arbora/client/http.py:34` (`HttpTransport`) posts to the generic route `arbora/api/http/openapi.py:21` serves.
- Served operations: `arbora/api/ops/fleet.py:48` (`FleetCatalogParams`), `arbora/api/ops/fleet.py:510` (`handle_fleet_call`) and the `fleet.call` spec at `arbora/api/ops/fleet.py:638`.
- Trace label: `arbora/observability/trace_ontology.py:32` (`TRACE_NODE_LABEL`).
- Store: none; `arbora/client/catalog_namespace.py:66` keeps no state and the engine owns every catalog fact.
- Existing rows: `ARBORA-FLEET-R018`, `ARBORA-FLEET-R019`, `ARBORA-FLEET-R037`, `ARBORA-OPS-R009`, `ARBORA-OPS-R025.1`.
- Cross-repo rows: none; `arbora/client/tools_cli.py:236` calls only arbora operations.

## Assumptions

- A-1: The served page bounds are the only bounds. Status: resolved-by-fact `arbora/client/tools_cli.py:89`. Decision: the console validates through `FleetCatalogParams` and keeps no copy.
- A-2: The engine names its ranking on the result. Status: resolved-by-fact `arbora/fleet/multiplexer_ops.py:804`. Decision: the seam refuses a query result with no engine ranking.
- A-3: Single-word codes cannot fill a Refuses clause. Status: decided D-1. Decision: `UNAVAILABLE` and `UNAUTHENTICATED` stay in the row prose.

## Gap sweep

- crud: n/a: the projection reads only, and run hands its effect to `fleet.call`
- consumers: ARBORA-CATALOG-PROJECTION-R001.2
- config: ARBORA-CATALOG-PROJECTION-R004.2
- docs: n/a: quickstart.md documents the commands and no row adds a document
- observability: ARBORA-CATALOG-PROJECTION-R007.3
- security-privacy: ARBORA-CATALOG-PROJECTION-R004.2
- performance: ARBORA-CATALOG-PROJECTION-R007.1
- deploy: n/a: the console ships in the existing package and adds no service
- non-goals: n/a: a filesystem view has no row, as the Non-goal section above states

## Contradictions

- same-repo: C-1
- cross-repo-index: none found; no other repository serves this console surface
- constitution: none found; the console adds no served operation or second route
- ecosystem-boundaries: none found; arbora owns the door and the engine owns ranking
- C-1: `ARBORA-CATALOG-PROJECTION-R005` said the run posts to the operation path, but `HttpTransport.invoke` posts to the generic route (`arbora/client/http.py:64`). Resolution: resolved ARBORA-CATALOG-PROJECTION-R005.

## Decisions

- D-1: A Refuses clause names only codes with an underscore. The single-word codes `UNAVAILABLE` and `UNAUTHENTICATED` stay in the row prose.
- D-2: A collision or a missing member is a client-side refusal that the console reports as exit 4. No served code exists for it.

## Alternatives

- A served `catalog.projection.list` operation. Rejected: it duplicates the served catalog list.
- A local text-match fallback for search. Rejected: it hides a ranking outage.
- A filesystem mount first. Rejected: it needs a platform runtime and lifecycle decisions.

## Review

- Author: spec-readiness author agent ARB-B
- Reviewer: spec-readiness reviewer agent ARB-B-REV
- R-1: R001.1 said a collision or a missing member refuses but named no code. The merge raises ValueError, which main maps to exit 4 with UNAVAILABLE (tools_cli.py:331, :564). Closed by: ARBORA-CATALOG-PROJECTION-R001.1 | decided D-2
- R-2: Checked every Refuses code. REGISTRY_DIGEST_MISMATCH (tools_cli.py:329), ARBORA_URL_UNCONFIGURED (:229), NOT_FOUND (:468) and SCOPE_REQUIRED (exit 3, :41) are real and reachable. Closed by: ARBORA-CATALOG-PROJECTION-R004.1 | decided D-1
- R-3: Checked R001.2, R002, R003, R005, R007.1 and R007.3 cites: _list 346, _search 395, http.py:21, :34, :64, openapi.py:21, fleet.py:48, :510, :638, trace_ontology.py:32, multiplexer_ops.py:804. All real. Closed by: ARBORA-CATALOG-PROJECTION-R005 | decided D-1
