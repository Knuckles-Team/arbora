# Contract — served world queries over the geospatial world model

Provider: medulla MEDULLA-GEOSPATIAL-R001
Provider: medulla MEDULLA-GEOSPATIAL-R002
Consumer: arbora ARBORA-WORLD-R001
Consumer: arbora ARBORA-WORLD-R004
Consumer: arbora ARBORA-WORLD-R008

## Wire shape

The six served `ask` operations `world.bbox`, `world.nearby`, `world.track`, `world.timeline`, `world.layers.rollup` and `world.entity.resolve` read the geospatial world model through one graph-backed port and serve typed envelopes; every operation reads and arbora stores nothing. Every served item carries `estimateKind` — the graph's value when it names one, `unreported` otherwise — and carries `source` and `observedAt` when the fact names one and is timed; ages are derived at read time, never stored. `world.track` serves one asset's fix record `{version, asset, fixes, count, first_seen, last_seen}`, keeping the `Fix` rows whose node id carries the asset's mark or whose `registeredMark`, `registration` or `callsign` property names it: the deterministic fix identity of the scion-sdk live-feed convention is `registration:reported-time`, so the mark is the join. The timeline window reads the `observedAt`, `eventTime` and `validFrom` time keys; `occurredAt` is a place IRI and is never read as a time. Every envelope echoes its query and names `version: 1`.

## Refusal codes

`UNAVAILABLE` when the port is unbound; `INVALID_ARGUMENT` for a malformed box, radius, window or entity, including a window bound that does not parse and a start after the end; `NOT_FOUND` for an unknown entity. A node labeled `Person` refuses as an unknown entity without disclosing the label: people are not a query type of the world model. An engine read failure surfaces as the SDK typed error, never as an empty envelope; an asset with no fixes is served as the empty record (`count: 0`), an answer, not a refusal.

## Authoritative types

The geospatial vocabulary classes and shapes are authoritative in medulla (`MEDULLA-GEOSPATIAL-R001`, `MEDULLA-GEOSPATIAL-R002`); the live-feed record types (`GeospatialFix`, `TrackedAsset`, `GeospatialEvent`, `CameraCoverage`) and `EstimateKind` (`observed`, `estimated`, `derived`) are authoritative in scion-sdk. Arbora serves these values without redefining them: observed facts are never relabelled and unreported facts never claim observed — `unreported` is the envelope's own fallback for a fact that names no estimate kind. The owner rows are in flight in their owner repositories: the medulla geospatial-world-model program and the scion-sdk geospatial live-feed program. This contract names the scion-sdk provider row once its owner defines it.

## Test vectors

`tests/world/test_world_ops_served.py::test_world_ops_serve_the_envelopes_and_refuse_unbound`, `tests/world/test_world_ops_served.py::test_bbox_refuses_an_inverted_box`, `tests/world/test_world_ops_served.py::test_entity_resolve_refuses_an_unknown_entity`, `tests/world/test_world_ops_served.py::test_every_envelope_echoes_its_query_and_version`, `tests/world/test_world_port_graph.py::test_the_port_reads_the_graph_as_the_bound_caller`, `tests/world/test_world_port_graph.py::test_track_serves_the_fix_record`, `tests/world/test_world_port_graph.py::test_timeline_serves_the_window`, `tests/world/test_world_port_graph.py::test_resolve_refuses_a_person_labeled_node`, `tests/world/test_world_queries.py::test_unreported_estimates_never_claim_observed`.
