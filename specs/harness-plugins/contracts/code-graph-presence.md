# Seam: the attach context learns whether a code graph exists

Provider: medulla MEDULLA-FEDERATED-QUERY-R654.8
Consumer: arbora ARBORA-HARNESS-PLUGINS-R019.1

Arbora reads the served `CodeNavigation` with one item. A non-empty answer means the caller's scope holds an indexed symbol. Arbora then adds one line to the attach context.

## Wire shape

Request: `CodeNavigation{action: "nav", limit: 1}`. Response: `{items: [{symbol, path, line, kind}]}`. An absent symbol answers no item and never a refusal.

## Refusal codes

`PERMISSION_DENIED` and `INVALID_ARGUMENT`. Arbora treats both, and a timeout, as no line.

## Authoritative types

- `crates/medulla-types/src/code_context.rs` in medulla

## Test vectors

- `tests/retrieval/test_code_context_served.py::test_code_navigation_reads_the_index` in medulla
- `tests/api/test_workstreams.py::test_code_graph_line_is_added_only_when_the_index_has_a_symbol` (new)
