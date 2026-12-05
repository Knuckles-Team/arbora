# Engine named graph target

Seam between `ARBORA-OPS` and Medulla. Owner rows: `MEDULLA-FEDERATED-QUERY-R740.5` in the medulla repository and `ARBORA-OPS-R978.1` in this repository.

Provider: medulla MEDULLA-FEDERATED-QUERY-R740.5
Consumer: arbora ARBORA-OPS-R978.1

## Wire shape

The graph write event object `{media_type, mode, body}` gains the optional string field `graph`, and `mode` gains the value `delete`. The served `Sparql` method gains the optional `graph`. An absent `graph` means the default graph. A graph is kept byte for byte.

## Refusal codes

Arbora forwards the engine's stable refusal code unchanged, including `GRAPH_ACCESS_DENIED` and `GRAPH_NOT_FOUND`. A pinned engine without the `graph` field makes a named-graph read refuse `UNAVAILABLE`.

## Owner rows

- Medulla: `MEDULLA-FEDERATED-QUERY-R740.5`.
- Arbora: `ARBORA-OPS-R978.1`.
