# Seam: SPARQL typed terms

Seam between `ARBORA-OPS-R857.6` in this repository and Medulla. Owner rows: `MEDULLA-FEDERATED-QUERY-R742.3` in the medulla repository.

Provider: medulla MEDULLA-FEDERATED-QUERY-R742.3
Consumer: arbora ARBORA-OPS-R857.6

## Wire shape

The engine returns each `SparqlResult` row cell as a `SparqlTerm` with `kind`, `value`, `datatype` and `language`. The protocol answer keeps datatype and language, and inventory and city reads take `term.value`.

## Refusal codes

- None of its own: a malformed cell is a client error before any arbora refusal.

## Authoritative types

- Medulla `SparqlResult` and `SparqlTerm`.
- `arbora/api/http/sparql.py`: the protocol rendering.

## Test vectors

- `tests/api/test_sparql_protocol.py::test_typed_terms_round_trip`.
