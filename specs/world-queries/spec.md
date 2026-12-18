# ARBORA-WORLD — Served world queries over the geospatial world model

Owner: arbora. Cross-repo IDs: `MEDULLA-GEOSPATIAL-R001`–`R005` (the vocabulary and mapping contract the served envelopes speak), `ARBORA-FLEET-R084` (the served-spatial-read pattern this family follows), `SCION-SOURCE-INGEST-R018` (the live-feed convention that lands the facts this family reads).

## Purpose

Query the world model — places, fixes, tracks, events — through served operations with admission, auth and the fleet's tenant isolation, so that every geospatial fact any admitted connector lands is queryable as one world instead of per-connector feeds.

## User Scenarios & Testing

### User Story 1 - Query the world as one world (Priority: P1)

As an agent behind the one door, I want to query the world model through served operations with admission, auth and the fleet's tenant isolation, so that every geospatial fact any admitted connector lands is queryable as one world instead of per-connector feeds.

**Acceptance Scenarios**:

1. **Given** the geospatial world model holds positioned facts inside a closed box, **When** a caller asks `world.bbox` through the one door, **Then** the served envelope keeps exactly those facts, ordered by id, each carrying its estimate kind.
2. **Given** the graph holds one asset's fixes, **When** a caller asks `world.track` with the asset's mark, **Then** the served record orders the fixes by reported time, and an asset with no fixes is served as the empty record, never as a refusal.
3. **Given** the served process did not compose the world port, **When** any `world.*` operation is invoked over HTTP or MCP, **Then** the call fails closed with typed `UNAVAILABLE` and reads nothing.

### User Story 2 - Every surface renders from one stable envelope (Priority: P1)

As a renderer author, I want one stable envelope per operation, served once, so that every surface — browser, terminal, desktop, city embed — answers from the same shapes and renderer parity is a tested contract, not a hope.

**Acceptance Scenarios**:

1. **Given** the graph holds facts across the twenty `geospatial-v1` classes, **When** a caller asks `world.layers.rollup`, **Then** the census counts every class with its estimate kinds, and unreported facts never count as observed.
2. **Given** any served envelope, **When** a surface reads it, **Then** the envelope echoes its query and names `version: 1`, so renderer parity is a tested contract.

### User Story 3 - An answer never claims more than the graph holds (Priority: P2)

As a steward of honesty, I want every served item to carry its estimate kind, its source and its observation time, and every refusal to be typed, so that an answer never claims more than the graph holds.

**Acceptance Scenarios**:

1. **Given** a fact whose `estimateKind` does not read, **When** any `world.*` operation serves it, **Then** the item carries `unreported`, never `observed`.
2. **Given** an event whose only time-shaped property is `occurredAt` — the mapping contract's place link, **When** `world.timeline` reads the graph, **Then** the event is not on the timeline, because `occurredAt` never reads as a time.

### User Story 4 - The world model holds places, never people (Priority: P1)

As an ethics steward, I want the world model's line enforced at the served surface: places, assets, events and infrastructure — never people.

**Acceptance Scenarios**:

1. **Given** a node labeled `Person` in the tenant graph, **When** `world.entity.resolve` reaches it through the by-id path, **Then** the call refuses `NOT_FOUND` as an unknown entity and never names the label.
2. **Given** any `world.*` read, **When** the port reads the graph, **Then** it reads only the world model's own labels: people are not a query type of the world model.

### Edge Cases

- An antimeridian-crossing box is refused, not silently split: west exceeding east is `INVALID_ARGUMENT`, a named limitation of this landing.
- An empty box answer and an asset with no fixes are the empty answer, never a refusal; an unknown entity is the family's one `NOT_FOUND` case.
- A fact that does not read — no coordinates, no time, no estimate kind — is served as what it is: absent fields, `unreported` — never as more than the graph holds.
- The by-id batch read can be pointed at any tenant node; the `Person` guard inspects the returned blob's labels and class declaration and refuses as an unknown entity, so a refusal never leaks the label.
- An engine read failure surfaces as the SDK typed error, never as an empty envelope.

## Why a new spec

Search: `specs/` holds no geospatial world-query spec; `git grep -i "geospatial\|world.bbox\|world.nearby" specs/` finds nothing. `fleet-catalog-and-tools` owns the fleet tenant's city layout (the ecosystem's own metaphor space, `MEDULLA-WORLD-VIEW` / worldview-v1); this spec owns real-world geospatial queries over the `geospatial-v1` vocabulary — a capability no spec owns, so a new area is warranted by the repo rule. The vocabulary is medulla-owned; the ingestion convention is scion-sdk-owned; this repo owns the served reads only.

## Scope and interfaces

Owned behavior: the six served read operations `world.bbox`, `world.nearby`, `world.track`, `world.timeline`, `world.layers.rollup` and `world.entity.resolve` (`arbora/api/ops/world.py`), the one graph-backed port they read through (`arbora/world/world_ports.py::GraphWorldPort`, composed by the served process beside the city port), the pure query functions they compute with (`arbora/world/queries.py`), the registry composition (`arbora/api/ops/registry_factory.py`) and the host binding (`arbora/mcp_server/served_finance.py::_with_world_port`).

Non-goals: the geospatial vocabulary and its shapes (medulla, `MEDULLA-GEOSPATIAL`); connector ingestion and certification (scion-sdk convention + connector repos, `SCION-SOURCE-INGEST-R018`); a native spatial index or engine spatial method (an engine row when the benchmark demands it — until then, as with the city layout, spatial facts are plain graph facts computed client-side); the globe renderers that consume these envelopes (Phase 5, `CITY-`/`OVERSTORY-`/`TUIG-`/`AXIL-` rows).

Robot world-model reads. The same world port also serves a robot's recorded episodes, its stored latent states, its prediction-error series and its planning rollouts (`world.episode.read`, `world.latent.search`, `world.prediction.error`, `world.rollout.list`), read from the engine's robotics family. These reads place no person in the world model: a panorama is returned by reference and its bytes pass through the media read path and its privacy rules. Actions are never started here; the governed path is `ARBORA-OPS-R994`.

## Requirements

- **FR-001**: The six served reads answer from the geospatial world model through the one door, with typed refusals and no writes. Rows: `ARBORA-WORLD-R001`.
- **FR-002**: The box read keeps exactly the positioned facts inside a closed WGS84 box. Rows: `ARBORA-WORLD-R002`.
- **FR-003**: The nearby read orders the positioned facts by great-circle distance. Rows: `ARBORA-WORLD-R003`.
- **FR-004**: The track read serves one asset's fix record in reported-time order. Rows: `ARBORA-WORLD-R004`.
- **FR-005**: The timeline read serves the facts whose time reads inside a closed window; `occurredAt` is the mapping contract's place link, never a time. Rows: `ARBORA-WORLD-R005`.
- **FR-006**: The rollup read censuses the twenty `geospatial-v1` classes with their honesty flags. Rows: `ARBORA-WORLD-R006`.
- **FR-007**: Entity resolution answers by node id or by mark, and never reads a `Person`-labeled node. Rows: `ARBORA-WORLD-R007`.
- **FR-008**: Every served item carries its honesty flag and every envelope echoes its query. Rows: `ARBORA-WORLD-R008`.
- **FR-009**: Episodes and stored latents are read through the one door as honest envelopes; frames travel by reference only. Rows: `ARBORA-WORLD-R010`.
- **FR-010**: Prediction error and planning rollouts are read through the one door, every predicted value is marked predicted, and no read can start an action. Rows: `ARBORA-WORLD-R011`.

## Open questions

None. Antimeridian-crossing boxes are a named limitation of this landing (an inverted box is refused); the rollup counts the twenty classes `geospatial-v1` declares and nothing else.

## Assumptions

- The engine serves no spatial method: positioned facts are plain graph facts and the queries are computed client-side (the `ARBORA-FLEET-R084` precedent); when a native spatial index lands in the engine, the port's reads are the seam it replaces.
- The geospatial vocabulary and shapes are medulla-owned (`MEDULLA-GEOSPATIAL-R001`, `MEDULLA-GEOSPATIAL-R002`); the live-feed convention is scion-sdk-owned (`SCION-SOURCE-INGEST-R018`); this spec owns the served reads only.
- The rollup censuses the twenty classes `geospatial-v1` declares and nothing else; which connectors are on stays `fleet.catalog`'s answer, never duplicated here.
- The Phase 5 renderers (`CITY-`, `OVERSTORY-`, `TUIG-`, `AXIL-` tracks) consume these envelopes; their rows land with the Phase 5 specs, and both globe tracks answer from these shapes (locked D1).
- Ages are derived at read time, never stored; arbora stores nothing and holds no second registry.

## Delivery mapping

Part: arbora.world.queries — Served world queries
Component: arbora served operations, world-query family. Surfaces: HTTP invoke pipeline and MCP `ask` verb through the one registry.
