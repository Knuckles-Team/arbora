# ARBORA-WORLD — Implementation plan

Governing spec: [spec.md](spec.md). Rows: [requirements.md](requirements.md).

## Summary

This plan states how `arbora` delivers the rows of `ARBORA-WORLD`. The live caller is the served invocation: the HTTP invoke pipeline and the MCP `ask` verb, both through the one registry. The owner is the `arbora` package: one ops module, one world package (pure queries + graph port), one host binding. The rows reuse the engine's existing node reads and the `ARBORA-FLEET-R084` served-read pattern, and add no second authority.

## Technical Context

- **Language/Version**: Python >=3.12 (the repository's pinned interpreter)
- **Primary Dependencies**: pydantic (params models), msgpack (engine blobs), the engine methods `GetNodesByLabel` and `GetNodePropertiesBatch` through `arbora.api.ops.engine_calls`
- **Storage**: N/A — every operation reads; arbora stores nothing
- **Testing**: pytest; each row names the proving test as `path::name`
- **Target Platform**: the served arbora process (HTTP + MCP + A2A surfaces share one application service)
- **Project Type**: served operations layer
- **Performance Goals**: bounded reads — one label read per class per call, each capped; the rollup is a low-cadence census
- **Constraints**: the engine serves no spatial method; spatial facts are plain graph facts computed client-side (the R084 precedent); vendor and engine calls go through the verified caller
- **Scale/Scope**: 8 active rows in this spec

## Constitution Check

- Organization constitution, spec-first change: pass. Every behaviour is a row of this spec with a bound test.
- Repository article, owner boundary: pass. Arbora builds served operations only — no facts, no store, no decision; the vocabulary stays medulla-owned and the ingestion stays scion-sdk-owned.
- Repository article, fail closed: pass. An uncomposed port is `UNAVAILABLE`; a malformed query is `INVALID_ARGUMENT`; an unknown entity is `NOT_FOUND`.

## Project Structure

- `arbora/world/__init__.py` (new — the world-query package)
- `arbora/world/queries.py` (new — the pure functions: haversine, box filter, time reading, track/timeline/rollup/resolve shaping)
- `arbora/world/world_ports.py` (new — `GraphWorldPort`, the label sets and the bounded reads)
- `arbora/api/ops/world.py` (new — six handlers and `operations()`)
- `arbora/api/ops/registry_factory.py` (existing — composes the world module)
- `arbora/mcp_server/served_finance.py` (existing — gains `_with_world_port` beside `_with_city_ports`)
- `arbora/mcp_server/served_invocation.py` (existing — chains `_with_world_port` into the bindings)
- `specs/world-queries/` (this suite)
- `specs/README.md` (existing — the index row)
- `tests/world/` (new — `__init__.py`, `test_world_queries.py`, `test_world_port_graph.py`, `test_world_ops_served.py`)

## Phase 0: Research

No unknowns. The served-read pattern was read from `ARBORA-FLEET-R084` (`arbora/api/ops/fleet_city.py`, `arbora/fleet/city_ports.py`, `tests/fleet/test_city_layout_served.py`); the graph read shape (`engine_send` + `node_rows`) and the host binding shape (`_with_city_ports`) are the city family's. The vocabulary the envelopes speak was read from medulla's `geospatial-v1.ttl` (the twenty classes, the datatype properties, `estimateKind`) and from the two landed connector declarations (the fix identity `registration:reported-time`; the earthquake's `occurredAt` as the mapping contract's place link — a `Place` reference, never a time the timeline reads).

## Phase 1: Design

### Existing system and reuse

The city family is the template and the bound: one ops module with `build_read_op` specs, one graph port reading through `engine_send`, one host binder, one registry composition, L2/L3 tests through the real `invoke` chokepoint. The world family joins the pattern unchanged. The pure functions reuse nothing spatial from the engine because the engine has no spatial method — the same reason `city_layout.py` exists.

### Architecture

`arbora/world/queries.py` holds the closed maths and shapers (haversine, box membership, time reading, item shaping, rollup counting, track and timeline ordering, resolve matching). `arbora/world/world_ports.py` holds the label sets, the bounded reads and the six typed port methods; refusals for malformed geometry are raised here, as the city port raises them. `arbora/api/ops/world.py` validates params, fetches the port from `context.services`, and serves the port's envelope unchanged.

### Interfaces and data model

Params models extend `Params` (extra forbidden). Envelopes are plain mappings with `version: 1`, an echoed query, `items`, `total` and `truncated` where a limit applies. Items carry `id`, `class`, `name`, `geoLatitude`, `geoLongitude`, `observedAt`, `estimateKind`, `source`; coordinates are canonical (`geoLatitude`/`geoLongitude`), reading the source's `latitude`/`longitude` when a geocoding stream lands them on a `Place`.

### Pre-untangled design

- **Owner.** arbora owns the served world-query family: the six handlers and their param models (`arbora/api/ops/world.py`), the graph-backed port (`arbora/world/world_ports.py::GraphWorldPort`) and the pure queries (`arbora/world/queries.py`); medulla owns the geospatial vocabulary and shapes, scion-sdk owns the live-feed convention that lands the facts, and the Phase 5 renderers own their screens.
- **Cohesion.** One module boundary per concern: the closed maths and shapers live in `arbora/world/queries.py`, the label sets, the bounded reads and the six typed port methods in `arbora/world/world_ports.py`, and the six handlers with their param models in `arbora/api/ops/world.py`; `arbora/api/ops/registry_factory.py` is the only place that curates which modules are registered.
- **Dependency direction.** The ops module and the world package depend downward on the engine-call helpers (`arbora/api/ops/engine_calls.py::engine_send`, `node_rows`) and the shared op helpers (`arbora/api/ops/_common.py`); the served process composes the port as a binding (`arbora/mcp_server/served_finance.py`); no world module imports the registry factory or the engine wire surface, and the engine depends on nothing here.
- **Interface depth.** A new abstraction, the one `WorldQueryPort` protocol (`arbora/api/ops/world.py`), with its two current call sites named by file: the handlers (`arbora/api/ops/world.py`) and the host binder (`arbora/mcp_server/served_finance.py::_with_world_port`); the caller sees only the six operation ids and their JSON schemas, admission, scope and refusal mapping stay behind the `invoke` chokepoint, and the internals (label sets, bounded reads, closed maths) stay private to `arbora/world/`.
- **Special cases.** The design treats uniformly what would otherwise be branches: an empty answer is an answer (an empty box, an asset with no fixes — served, never refused); an untimeable fact is simply not on the timeline; an unreadable estimate kind reads `unreported`, never a new kind; a `Person`-labeled node refuses on every path as an unknown entity, the one special case being the by-id batch read the label-scoped reads cannot reach, where the guard inspects the returned blob. An antimeridian-crossing box is refused by the box guard, not split by a special branch.
- **State.** arbora holds no state of its own: every operation reads, the graph is the only store, the rollup's layer registry is the graph itself, and ages are derived at read time, never stored; the only per-call values are the caller's page limit within the param model's cap and the envelope's `generated_at`.
- **Environment.** Nothing varies by deployment: the served process composes the port beside the city port (`arbora/mcp_server/served_invocation.py`), a process that did not compose it fails closed with `UNAVAILABLE`, and the read bound is a module constant (`arbora/world/world_ports.py::LABEL_LIMIT`), not configuration.

### Live integration path

A caller invokes `world.bbox` over HTTP or asks it over MCP; the pipeline validates params, the handler takes the composed `world_queries` port and serves its envelope. The served process composes the port beside the city port; a process that did not compose it fails closed with `UNAVAILABLE`.

### Quality and release gates

`uvx pre-commit run --all-files` and `uv run pytest tests/world` at the repository gates; hosted CI is the merge gate.

### Risks, alternatives, and decisions

- Decision: client-side computation over bounded label reads, not an engine spatial method — the R084 precedent; when a native index lands in the engine, the port's reads are the seam it replaces.
- Decision: one port under one service name (`world_queries`) serving all six operations — the city family binds four names for four ports' methods; the world family is one reader.
- Decision: `estimateKind` defaults to `unreported`, never `observed` — the honesty flag is served, never invented.
- Decision: antimeridian-crossing boxes are refused, not silently split — a named limitation, cheaper to lift than to fake.
- Risk: label reads scale with the census. Mitigation: every read is capped; the rollup is low-cadence; the seam to an engine method is the port.

## Phase 2: Task approach

`tasks.md` holds one task per row, family root first. Rows that depend on none run in parallel. A task is checked when its `Spec:` trailer is on the default branch.

## Complexity Tracking

None. The constitution check passed.

## Build contract

- `uvx pre-commit run --all-files` runs the repository's lint, format and spec gates.
- `uv run pytest tests/world` runs the proving tests.
- A change adds no scanner suppression and no duplicate implementation of an engine method.

## Production caller chain

- `ARBORA-WORLD-R001`: `arbora/api/http/routes.py` -> `arbora/api/invoke/pipeline.py` -> `arbora/api/ops/world.py::handle_*` -> `arbora/world/world_ports.py::GraphWorldPort` -> `engine_send`; over MCP, `arbora/api/mcp/verbs.py` (`ask`) -> the same handler; the host binds the port in `_with_world_port` (`arbora/mcp_server/served_finance.py`) and the registry factory composes `world`.
- `ARBORA-WORLD-R002`–`R007`: the same chain, one port method each.
- `ARBORA-WORLD-R008`: the shaping in `arbora/world/queries.py` every envelope passes through.

## Cross-repo seams

- Binds the medulla geospatial vocabulary `crates/medulla-core/ontology/geospatial-v1.ttl` for the reads `ARBORA-WORLD-R001` serves: the medulla geospatial-world-model program owns the vocabulary rows and they are in flight. The envelopes speak the core namespace's class and property names; arbora declares none of them. The contracts name a provider row once its owner defines it.
- Binds the medulla mapping contract `specs/geospatial-world-model/contracts/connector-geospatial-mapping.md`: estimate kinds and provenance ride the evidence spine; arbora serves what the graph holds. The served side is the rollup `ARBORA-WORLD-R006`, which counts the honesty flag, and the envelope `ARBORA-WORLD-R008`, which serves it.
- Binds the scion-sdk live-feed convention `specs/scion-source-ingest/contracts/geospatial-live-feed.md` for the fix record `ARBORA-WORLD-R004` serves: the scion-sdk geospatial live-feed program owns the convention row and it is in flight. The fix identity `registration:reported-time` is the join `world.track` reads.
- Feeds the Phase 5 renderer tracks (`CITY-`, `OVERSTORY-`, `TUIG-`, `AXIL-` rows): these envelopes are the single source of truth both renderers consume (locked D1). The served side is `ARBORA-WORLD-R008`, emitted by the family root `ARBORA-WORLD-R001`.
- Binds the medulla robotics family for the reads `ARBORA-WORLD-R010` and `ARBORA-WORLD-R011` serve: the episode read, the latent search, the prediction error and the rollouts. Contract: [contracts/robot-world-reads.md](contracts/robot-world-reads.md).
