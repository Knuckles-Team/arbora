# ARBORA-WORLD-001 — Served world queries over the geospatial world model

Owner: arbora. Cross-repo IDs: `MEDULLA-GEOSPATIAL-R001`–`R005` (the vocabulary and mapping contract the served envelopes speak), `ARBORA-FLEET-R084` (the served-spatial-read pattern this family follows), `SCION-SOURCE-INGEST-R018` (the live-feed convention that lands the facts this family reads).

## Purpose and user stories

As an agent behind the one door, I want to query the world model — places, fixes, tracks, events — through served operations with admission, auth and the fleet's tenant isolation, so that every geospatial fact any admitted connector lands is queryable as one world instead of per-connector feeds.

As a renderer author, I want one stable envelope per operation, served once, so that every surface — browser, terminal, desktop, city embed — answers from the same shapes and renderer parity is a tested contract, not a hope.

As a steward of honesty, I want every served item to carry its estimate kind, its source and its observation time, and every refusal to be typed, so that an answer never claims more than the graph holds.

As an ethics steward, I want the world model's line enforced at the served surface: places, assets, events and infrastructure — never people.

## Why a new spec

Search: `specs/` holds no geospatial world-query spec; `git grep -i "geospatial\|world.bbox\|world.nearby" specs/` finds nothing. `fleet-catalog-and-tools` owns the fleet tenant's city layout (the ecosystem's own metaphor space, `MEDULLA-WORLD-VIEW` / worldview-v1); this spec owns real-world geospatial queries over the `geospatial-v1` vocabulary — a capability no spec owns, so a new area is warranted by the repo rule. The vocabulary is medulla-owned; the ingestion convention is scion-sdk-owned; this repo owns the served reads only.

## Scope and interfaces

Owned behavior: the six served read operations `world.bbox`, `world.nearby`, `world.track`, `world.timeline`, `world.layers.rollup` and `world.entity.resolve` (`arbora/api/ops/world.py`), the one graph-backed port they read through (`arbora/world/world_ports.py::GraphWorldPort`, composed by the served process beside the city port), the pure query functions they compute with (`arbora/world/queries.py`), the registry composition (`arbora/api/ops/registry_factory.py`) and the host binding (`arbora/mcp_server/served_finance.py::_with_world_port`).

Non-goals: the geospatial vocabulary and its shapes (medulla, `MEDULLA-GEOSPATIAL`); connector ingestion and certification (scion-sdk convention + connector repos, `SCION-SOURCE-INGEST-R018`); a native spatial index or engine spatial method (an engine row when the benchmark demands it — until then, as with the city layout, spatial facts are plain graph facts computed client-side); the globe renderers that consume these envelopes (Phase 5, `CITY-`/`OVERSTORY-`/`TUIG-`/`AXIL-` rows).

## Open questions

None. Antimeridian-crossing boxes are a named limitation of this landing (an inverted box is refused); the rollup counts the twenty classes `geospatial-v1` declares and nothing else.

## Delivery mapping

Component: arbora served operations, world-query family. Surfaces: HTTP invoke pipeline and MCP `ask` verb through the one registry.