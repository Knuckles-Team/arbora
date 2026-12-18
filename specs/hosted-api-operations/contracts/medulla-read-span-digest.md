# Seam: Read span table-of-contents digest

Seam between `ARBORA-OPS-R868.1` in this repository and Medulla. Owner rows: `MEDULLA-DECISION-ENGINE-R153.7` in the medulla repository.

Provider: medulla MEDULLA-DECISION-ENGINE-R153.7
Consumer: arbora ARBORA-OPS-R868.1

## Wire shape

The engine's `ReadSpan` takes `document_id`, `revision`, `line_start` and `line_end`. Until the engine accepts `toc_digest`, arbora checks a caller's digest against the listed table and refuses `TOC_DIGEST_STALE` before the read; once the field exists the digest is forwarded and the engine's refusal passes through.

## Refusal codes

- `TOC_DIGEST_STALE`: the digest differs from the document's current table.

## Authoritative types

- Medulla `MethodReadSpanParams` and `ReadSpanResult`.
- `arbora/api/ops/retrieval.py`: `retrieval.span.read`.

## Test vectors

- `tests/api/test_retrieval_ops.py::test_a_stale_toc_digest_refuses_before_the_read`.
