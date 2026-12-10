# Contract — the connector geospatial mapping the served reads bind

Provider: medulla MEDULLA-GEOSPATIAL-R001
Provider: medulla MEDULLA-GEOSPATIAL-R002
Consumer: arbora ARBORA-WORLD-R006

## Wire shape

The mapping contract (`specs/geospatial-world-model/contracts/connector-geospatial-mapping.md`, medulla) lands every admitted connector feed as geospatial facts: positions are `Fix` nodes with `geoLatitude`, `geoLongitude` and `observedAt`, assets are `Aircraft`, `Vessel`, `SpaceObject`, `GroundStation` or `Camera` nodes carrying their `registeredMark`, events carry their time keys (`observedAt`, `eventTime`, `validFrom`) with `occurredAt` as a `Place` link, and every fact carries its `estimateKind` and provenance on the evidence spine. The served side reads those facts through the engine's existing node reads (`GetNodesByLabel`, `GetNodePropertiesBatch`) and returns what the graph holds: the rollup (`ARBORA-WORLD-R006`) censuses the twenty classes with their `estimate_kinds` counts (`observed`, `estimated`, `derived`, `unreported`) and `latest_observed_at`; the honest envelope (`ARBORA-WORLD-R008`) serves `estimateKind`, `source` and `observedAt` per item. arbora declares no class, no shape and no second registry.

## Refusal codes

The mapping side never refuses a served read: the seam's refusals are the family's closed set — `UNAVAILABLE` when the port is unbound, `INVALID_ARGUMENT` for a malformed box, radius, window or entity, `NOT_FOUND` for an unknown entity. A class the mapping never lands is served at `count: 0`, never refused; a fact whose `estimateKind` does not read is served `unreported`, never refused and never relabelled.

## Authoritative types

The geospatial vocabulary — the twenty classes and their datatype properties — is authoritative in medulla (`MEDULLA-GEOSPATIAL-R001`); the shapes and the honesty flag are authoritative in medulla (`MEDULLA-GEOSPATIAL-R002`). The live-feed record types (`GeospatialFix`, `TrackedAsset`, `GeospatialEvent`, `CameraCoverage`) and `EstimateKind` (`observed`, `estimated`, `derived`) are authoritative in scion-sdk (`SCION-SOURCE-INGEST-R018`). arbora serves these values without redefining them.

## Test vectors

`tests/world/test_world_port_graph.py::test_rollup_censuses_the_twenty_classes`, `tests/world/test_world_queries.py::test_rollup_counts_every_class_and_estimates`, `tests/world/test_world_queries.py::test_unreported_estimates_never_claim_observed`.
