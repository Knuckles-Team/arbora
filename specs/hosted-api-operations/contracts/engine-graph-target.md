# Engine named graph target

Seam between `ARBORA-OPS` and Medulla. The graph store protocol addresses one named graph per request; the engine resolves the graph against the caller's graph access.

Provider: medulla MEDULLA-FEDERATED-QUERY-R740.5
Consumer: arbora ARBORA-OPS-R978.1

## Wire shape

The graph write event object `{media_type, mode, body}` gains the optional string field `graph`, and `mode` gains the value `delete`. The served `Sparql` method gains the optional `graph`. An absent `graph` means the default graph. A graph is kept byte for byte.

## Refusal codes

Arbora forwards the engine's stable refusal code unchanged, including `GRAPH_ACCESS_DENIED` and `GRAPH_NOT_FOUND`. A pinned engine without the `graph` field makes a named-graph read refuse `UNAVAILABLE`.

## Authoritative types

- `crates/medulla-protocol-types/src/protocol/method/method_07.rs` in medulla (planned by R740.5).
- `arbora/api/http/sparql.py`.

## Test vectors

- `tests/api/test_sparql_protocol.py::test_graph_parameter_selects_exactly_one_target_and_preserves_the_iri`.
- `tests/api/test_sparql_protocol_named_graphs_served.py`.
