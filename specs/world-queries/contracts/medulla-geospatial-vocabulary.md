# Contract — the medulla geospatial vocabulary the envelopes speak

Provider: medulla MEDULLA-GEOSPATIAL-R001
Consumer: arbora ARBORA-WORLD-R002

## Wire shape

The geospatial vocabulary (`geospatial-v1`, medulla's `crates/medulla-core/ontology/geospatial-v1.ttl`) declares the twenty classes the world model holds — the assets of movement and observation, the places of movement, the motion record and the four event classes — and the datatype properties the served envelopes read: `geoLatitude`/`geoLongitude`, `observedAt`, `eventTime`, `validFrom`, `estimateKind`, `registeredMark`/`registration`/`callsign` and `source`. The served reads speak the core namespace's class and property names without declaring any of them: the box read (`ARBORA-WORLD-R002`) serves the positioned facts the vocabulary declares, each item carrying `id`, `class`, `name`, `geoLatitude`, `geoLongitude`, `observedAt`, `estimateKind` and `source`. arbora declares no class, no property and no second vocabulary.

## Refusal codes

The vocabulary side never refuses a served read: the refusals are the family's closed set — `UNAVAILABLE` when the port is unbound, `INVALID_ARGUMENT` for a malformed box, radius, window or entity, `NOT_FOUND` for an unknown entity. A class the vocabulary declares but the graph never lands is served empty (an empty box answer, `count: 0`), never refused; a property that does not read is served absent, never guessed.

## Authoritative types

The classes, shapes and datatype properties are authoritative in medulla (`MEDULLA-GEOSPATIAL-R001`, `MEDULLA-GEOSPATIAL-R002`); the live-feed record types and `EstimateKind` are authoritative in scion-sdk. arbora serves these values without redefining them: observed facts are never relabelled and unreported facts never claim observed.

## Test vectors

`tests/world/test_world_port_graph.py::test_bbox_serves_the_box_envelope_and_dedupes`, `tests/world/test_world_queries.py::test_bbox_keeps_only_points_in_the_box`, `tests/world/test_world_port_graph.py::test_rollup_censuses_the_twenty_classes`.
