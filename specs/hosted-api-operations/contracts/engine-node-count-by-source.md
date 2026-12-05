# Engine node count by source and class

Seam between `ARBORA-OPS` and Medulla. Owner rows: `MEDULLA-FEDERATED-QUERY-R755` and `MEDULLA-FEDERATED-QUERY-R755.1` in the medulla repository and `ARBORA-OPS-R970` and `ARBORA-OPS-R965` in this repository.

Provider: medulla MEDULLA-FEDERATED-QUERY-R755
Consumer: arbora ARBORA-OPS-R970

## Wire shape

The served method `NodeCountBySource` takes no parameters and is sent on the graph being counted. Its result is `{node_count, by_source: [{source, node_count}], by_class: [{class, node_count}]}`. `source` is the connector server key in a node's provenance and `class` is a class IRI. Both lists are ordered by count descending, then by name, and count only nodes the caller may read.

## Refusal codes

Arbora forwards the engine's stable refusal code unchanged. A pinned engine that does not declare the method makes the operation refuse `UNAVAILABLE` without sending it.

## Owner rows

- Medulla: `MEDULLA-FEDERATED-QUERY-R755` and `MEDULLA-FEDERATED-QUERY-R755.1`.
- Arbora: `ARBORA-OPS-R970` and `ARBORA-OPS-R965`.
