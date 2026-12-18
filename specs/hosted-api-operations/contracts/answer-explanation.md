# Answer explanation by reference

Seam between `ARBORA` and the repositories named below. The medulla side of the seam is `federated-query-and-reasoning/contracts/answer-explanation.md` in the medulla repository; this file is the arbora side and holds no second definition of the engine behaviour.

Provider: medulla MEDULLA-FEDERATED-QUERY-R944
Provider: medulla MEDULLA-FEDERATED-QUERY-R941
Provider: medulla MEDULLA-UNIFIED-DATA-PLANE-R940
Provider: medulla MEDULLA-FEDERATED-QUERY-R944.1
Provider: medulla MEDULLA-FEDERATED-QUERY-R944.3
Consumer: arbora ARBORA-OPS-R998
Consumer: arbora ARBORA-OPS-R998.1
Consumer: arbora ARBORA-OPS-R998.2

## Wire shape

- `ARBORA-OPS-R998.1`: request `entailment` optional; result and meta gain `answer_ref`. Wire change: yes (additive fields).
- `ARBORA-OPS-R998.2`: operation `answer.explain` (verb why, effect READ, scope `kg:read`). Wire change: yes (one operation).

## Refusal codes

- `QUERY_BUDGET_EXCEEDED`: the query-time entailment did not fit its bound; resubmit as analytical.
- `SCHEMA_INCONSISTENT`: the attached schema is inconsistent; the answer carries its premises.
- `ANSWER_REF_EXPIRED`: the reference is unknown, expired, evicted or belongs to another owner scope.
- `ANSWER_REF_STALE`: the graph version, schema digest or a bound view digest changed since the answer.
- `INVALID_ARGUMENT`: `row` is at or past the row count.

## Authoritative types

- `ARBORA-OPS-R998.1`: `QueryNlResult` gains `answer_ref: str` and `entailment: EntailmentInfo` (`regime: str`, `schema_digest: str`, `freshness: str`); `meta` gains `answer_ref`.
- `ARBORA-OPS-R998.2`: `ExplainParams` (`answer_ref: str`, `row: int`); answer `AnswerExplanation` (`row_id: str`, `uql: str`, `rules: list[str]`, `sources: list[dict]`, `proof: dict`).

## Test vectors

- `tests/api/test_query_nl_answer_ref.py::test_query_nl_returns_answer_ref_in_the_result_and_the_meta`.
- `tests/api/test_answer_explain.py::test_explain_forwards_reference_and_row_and_returns_the_engine_body_unchanged`.
- The provider tests named in the medulla contract are the shared vectors; each side proves its calls against the same requests and refusal codes.
