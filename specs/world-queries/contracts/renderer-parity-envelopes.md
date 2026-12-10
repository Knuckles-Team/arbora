# Contract — the served envelopes as the renderer parity seed

Provider: arbora ARBORA-WORLD-R008
Consumer: arbora ARBORA-WORLD-R001

## Wire shape

The six served envelopes — `world.bbox` `{version, bbox, labels, items, total, truncated}`, `world.nearby` `{version, center, radius_km, items, total, truncated}`, `world.track` `{version, asset, fixes, count, first_seen, last_seen}`, `world.timeline` `{version, window, items, total, truncated}`, `world.layers.rollup` `{version, layers, classes_total, generated_at}` and `world.entity.resolve` `{version, entity, found, node}` — are the single source of truth the Phase 5 renderer tracks consume (locked D1): both globe tracks answer from these shapes, which makes renderer parity a tested contract, not a hope. Every item carries `id`, `class`, `name`, `geoLatitude`, `geoLongitude`, `observedAt`, `estimateKind` and `source` where the fact names them; every envelope echoes its query and names `version: 1`. The renderer tracks' own rows (`CITY-`, `OVERSTORY-`, `TUIG-`, `AXIL-`) land with the Phase 5 specs; this contract names the rows that exist today — the served family emits the envelopes under the parity rule.

## Refusal codes

A renderer never sees a refusal it cannot type: `UNAVAILABLE` when the port is unbound, `INVALID_ARGUMENT` for a malformed box, radius, window or entity, `NOT_FOUND` for an unknown entity — the one closed set the family serves, so a surface renders one error shape. An empty answer is served as the empty answer (an empty box, an asset with no fixes), never as a refusal a renderer must special-case.

## Authoritative types

The envelope shapes are arbora's served projection (`ARBORA-WORLD-R008`); the fact types behind them are authoritative in medulla (`MEDULLA-GEOSPATIAL-R001`) and scion-sdk (`SCION-SOURCE-INGEST-R018`). arbora serves the values without redefining them: observed facts are never relabelled and unreported facts never claim observed.

## Test vectors

`tests/world/test_world_ops_served.py::test_every_envelope_echoes_its_query_and_version`, `tests/world/test_world_ops_served.py::test_world_ops_serve_the_envelopes_and_refuse_unbound`, `tests/world/test_world_port_graph.py::test_bbox_serves_the_box_envelope_and_dedupes`, `tests/world/test_world_port_graph.py::test_track_serves_the_fix_record`.
