# Engine node count by source and class

Seam between `ARBORA-OPS` and Medulla. The engine counts the nodes of one graph by the connector that produced them and by class. Arbora serves the per-source totals as graph statistics and groups the per-class totals by owning module.

Provider: medulla MEDULLA-FEDERATED-QUERY-R755
Provider: medulla MEDULLA-FEDERATED-QUERY-R755.1
Consumer: arbora ARBORA-OPS-R970
Consumer: arbora ARBORA-OPS-R965

## Wire shape

The served method `NodeCountBySource` takes no parameters and is sent on the graph being counted. Its result is `{node_count, by_source: [{source, node_count}], by_class: [{class, node_count}]}`. `source` is the connector server key in a node's provenance and `class` is a class IRI. Both lists are ordered by count descending, then by name, and count only nodes the caller may read.

## Refusal codes

Arbora forwards the engine's stable refusal code unchanged. A pinned engine that does not declare the method makes the operation refuse `UNAVAILABLE` without sending it.

## Authoritative types

- `crates/medulla-protocol-types/src/result_contract/graph.rs` in medulla (planned by R755).
- `arbora/api/ops/graph_limits.py` and `arbora/api/ops/tenant_graphs.py`.

## Test vectors

- `crates/medulla-server-served-tests/src/split_tests/node_count_by_source_tests.rs` in medulla.
- `tests/api/test_graph_nodes_ops.py` and `tests/api/test_ops_tenants_graphs.py`.
