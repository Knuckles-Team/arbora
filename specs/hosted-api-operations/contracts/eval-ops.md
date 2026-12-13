# Eval operations seam contract

Provider: medulla MEDULLA-DECISION-ENGINE-R904
Provider: medulla MEDULLA-DECISION-ENGINE-R904.2
Provider: medulla MEDULLA-DECISION-ENGINE-R904.3
Provider: medulla MEDULLA-DECISION-ENGINE-R904.5
Provider: medulla MEDULLA-DECISION-ENGINE-R904.6
Provider: medulla MEDULLA-DECISION-ENGINE-R652.10
Provider: meristem MERISTEM-RUN-R021.6
Consumer: arbora ARBORA-OPS-R992
Consumer: arbora ARBORA-OPS-R992.1
Consumer: arbora ARBORA-OPS-R992.2
Consumer: arbora ARBORA-OPS-R992.3
Consumer: arbora ARBORA-OPS-R992.4

## Wire shape

Medulla owns every eval fact. The engine serves the five `DecisionEval` arms `DatasetCurate`,
`DatasetRead`, `DisagreementList`, `DisagreementResolve` and `DriftStatus` under scope
`admin:decision-eval` (`MEDULLA-DECISION-ENGINE-R904.6`); arbora serves the door operations
`eval.dataset.curate`, `eval.dataset.read`, `eval.disagreement.list`,
`eval.disagreement.resolve`, `eval.shadow.route`, `eval.shadow.status` and
`eval.feedback.ingest`, each forwarding the engine arm as the verified caller. Arbora holds no
dataset, no queue state, no split table and no eval fact: the requests and answers are the
engine's wire types unchanged, the tenant comes from the verified caller, and the feedback
signals record through the engine's evidence path (`MEDULLA-DECISION-ENGINE-R652.10`) that the
drift kernel of `MEDULLA-DECISION-ENGINE-R904.5` reads. Shadow grading runs in the eval mode of
the in-run harness (`MERISTEM-RUN-R021.6`); the sample facts of
`MEDULLA-DECISION-ENGINE-R904.2` are stored by the engine. Medulla and meristem never call
arbora.

## Refusal codes

The engine refuses with its own typed codes — `EVAL_DATASET_WINDOW_EMPTY`,
`EVAL_DATASET_PII_REFUSED`, `EVAL_DATASET_CONTAMINATED`, `EVAL_SAMPLES_K_OUT_OF_RANGE`,
`DISAGREEMENT_UNKNOWN`, `DISAGREEMENT_ALREADY_RESOLVED`, `PARAMETER_INVALID` — and arbora passes
them through unchanged through the shared envelope. Arbora's own codes are `SCOPE_REQUIRED`,
`PRINCIPAL_NOT_ALLOWED`, `INVALID_ARGUMENT` and `UNAVAILABLE` from the invoke pipeline. No
fallback and no re-mapping exists on either side.

## Authoritative types

Dataset windows, sample facts, disagreement records, cost facts, drift facts and evidence records
are medulla types reached through the generated client; arbora forwards them as received values
and publishes their closed schemas for generated client types. The shadow route registration and
the case-set references are arbora request models whose payloads name engine digests only. The
feedback kinds (`accepted`, `edited`, `retracted`, `corrected`) are arbora's enum; every other
field is an engine digest or reference.

## Test vectors

- `MEDULLA-DECISION-ENGINE-R904.6` <-> `ARBORA-OPS-R992.1`: a fixture engine answers
  `DatasetCurate` and `DatasetRead`; the door forwards both as the verified caller;
  `tests/api/test_eval_ops.py::test_dataset_ops_forward_the_engine_arm_as_the_verified_caller`
  (planned).
- `MEDULLA-DECISION-ENGINE-R904.3` <-> `ARBORA-OPS-R992.2`: a fixture disagreement record pages
  through the list; a human resolve records; a delegated principal refuses.
- `MERISTEM-RUN-R021.6` <-> `ARBORA-OPS-R992.3`: a registered shadow route mirrors a seeded
  sample of live traffic and records the harness grade without serving the shadow answer.
- `MEDULLA-DECISION-ENGINE-R652.10` <-> `ARBORA-OPS-R992.4`: one feedback signal records one
  evidence record; a repeated ingest under the same key answers the same record.
