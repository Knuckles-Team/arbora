# Seam: SPARQL typed terms

Seam between `ARBORA-FLEET-R130` in this repository and Medulla. Owner rows: `MEDULLA-FEDERATED-QUERY-R742.3` in the medulla repository.

Provider: medulla MEDULLA-FEDERATED-QUERY-R742.3
Consumer: arbora ARBORA-FLEET-R130

## Wire shape

The engine returns each `SparqlResult` row cell as a `SparqlTerm` with `kind`, `value`, `datatype` and `language`, where earlier engines returned strings. The typed `sparql` read is the one SPARQL read of the client.

## Refusal codes

- None of its own: a malformed cell is a client error before any arbora refusal.

## Authoritative types

- Medulla `SparqlResult` and `SparqlTerm`.
- `arbora/mcp_server/backing/_arbora_action_engine.py`: the generated engine actions.

## Test vectors

- `tests/mcp_server/test_arbora_manifest_matches_client.py::test_every_manifest_action_is_a_client_method`.
