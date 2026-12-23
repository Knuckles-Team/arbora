# Seam: comparison re-runs, the weekly report and the release questions

Governing spec: [spec.md](../spec.md).
Provider: medulla MEDULLA-DECISION-ENGINE-R707.7.2
Provider: medulla MEDULLA-DECISION-ENGINE-R707.7.10
Provider: medulla MEDULLA-DECISION-ENGINE-R817.12
Provider: medulla MEDULLA-SDLC-R014.6
Provider: medulla MEDULLA-SDLC-R018.12
Provider: medulla MEDULLA-SDLC-R018.13
Consumer: arbora ARBORA-OPS-R022.2.14
Consumer: arbora ARBORA-OPS-R022.2.15
Consumer: arbora ARBORA-OPS-R853.8

## Wire shape

- `ARBORA-OPS-R022.2.14`: a schedule with `task_kind` `comparison.rerun` and `spec` `{comparison_id}`. The run sends `ComparisonRecord` ops, and `open` names the carried levels. The status of a cited row is read with the competency questions.
- `ARBORA-OPS-R022.2.15`: a schedule with `task_kind` `evolution.weekly` and `spec` `{weekday, time_zone, readers[]}`. An empty `readers` means the person who set up the schedule. The run submits the evolution pass job and reads one `EvolutionReport` node.
- `ARBORA-OPS-R853.8`: `spec.query` with the four release questions, `release.job.record` with the kind `smoke`, and the governed kind `release.signoff` with `{release, artifact_digests[], scope_digest, over_size_reason?}`.

## Refusal codes

- `COMPARISON_NOT_FOUND`, `EVOLUTION_PERIOD_OPEN`, `COMPETENCY_SUBJECT_UNKNOWN`, `RELEASE_DIGEST_MISMATCH` and `RELEASE_ORDER_CYCLE` pass through from the engine.
- `GOVERNED_SELF_APPROVAL`, `GOVERNED_APPROVER_NOT_AUTHORIZED` and `GOVERNED_EXPIRED` pass through for the sign-off.

## Authoritative types

The engine types of the provider rows. Arbora defines the schedule `spec` models in `arbora/api/ops/schedules.py`.

## Test vectors

- `tests/evolution/test_comparison_rerun.py::test_a_release_or_a_changed_row_starts_one_run_in_seven_days`.
- `tests/evolution/test_weekly_report.py::test_a_week_gives_one_report_and_one_message_per_subscriber`.
- `tests/api/test_release_signoff_served.py::test_readiness_names_the_sign_off_and_one_person_approves_it`.
