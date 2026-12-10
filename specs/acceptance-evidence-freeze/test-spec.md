# ARBORA-ACCEPTANCE — Test specification

| Test ID | Requirement | Level | Setup and input | Expected observation | Evidence |
|---|---|---|---|---|---|
| T-001 | ARBORA-ACCEPTANCE-R001, ARBORA-ACCEPTANCE-R001.1 | Unit | A fixture `status.json` with one requirement carrying `merged_head`, `test`, and `consumer` evidence all at the same commit. | `gaps_for_status` returns an empty list for that requirement. | PENDING |
| T-002 | ARBORA-ACCEPTANCE-R001, ARBORA-ACCEPTANCE-R001.1 | Unit | A fixture `status.json` with a `LANDED` requirement carrying only `merged_head` evidence. | `gaps_for_status` returns a `RequirementGap` naming that requirement with `missing_kinds` containing `test` and `operational`. | PENDING |
| T-003 | ARBORA-ACCEPTANCE-R003 | Unit | A fixture `status.json` with a requirement whose `consumer` receipt is recorded at an older commit than its current `merged_head`. | `gaps_for_status` reports `operational` as missing even though a `consumer` entry exists in the array. | PENDING |
| T-004 | ARBORA-ACCEPTANCE-R001.1 | Refusal | `load_status` called against a path that does not exist, and against a path containing invalid JSON. | Both calls raise `AcceptanceEvidenceError`; neither returns an empty or default-passing result. | PENDING |
| T-005 | ARBORA-ACCEPTANCE-R004 | CLI | `main()` invoked against the fixture directory from T-001/T-002 combined. | Process exits `1`, prints exactly the T-002 requirement's ID and missing kinds, and running it twice in a row produces byte-identical stdout. | PENDING |

## Negative and boundary cases

A requirement absent from `status.json`'s `requirements` array is out of this checker's scope (that absence is already a `check_public_specs.py` structural error). A requirement in `SPECIFIED` or `BUILDING` state is never reported as a gap — only `LANDED`/`CLOSED` rows are candidates for `ACCEPTED`. A `status.json` that is syntactically valid JSON but not an object (for example, a bare array) refuses via `AcceptanceEvidenceError` rather than raising an unrelated `AttributeError`.

## Quality and release proof

Run `python3 -m pytest tests/test_check_acceptance_evidence.py -q` from the repository root. Run `python3 scripts/check_public_specs.py` to confirm this spec's own four documents and `status.json` satisfy the existing structural gate unchanged. Record the exact commit and pass/fail in this spec's `status.json` evidence array before any requirement here moves past `SPECIFIED`.

## Entries added for rows without a prior entry

| Test ID | Requirement | Expected observation |
|---|---|---|
| T-ARBORA-ACCEPTANCE-R006.5 | ARBORA-ACCEPTANCE-R006.5 | Test: `tests/scenarios/test_scenario_stack.py::test_stack_serves_mcp_and_http_over_one_engine`. |
| T-ARBORA-ACCEPTANCE-R006.6 | ARBORA-ACCEPTANCE-R006.6 | Test: `tests/scenarios/test_ephemeral_stack.py::test_stack_is_disposable_loopback_only_and_names_three_fixture_connectors` runs in every pull request; `::test_compose_stack_ready_within_budget` runs in the nightly job. |
| T-ARBORA-ACCEPTANCE-R006.7 | ARBORA-ACCEPTANCE-R006.7 | Test: `tests/scenarios/test_p5_cross_source.py::test_answers_join_connectors_and_virtual_graphs_with_coverage` runs in the nightly job against the ephemeral stack. |

## Entries added for rows without a prior entry

| Test ID | Requirement | Expected observation |
|---|---|---|
| T-ARBORA-ACCEPTANCE-R006.1 | ARBORA-ACCEPTANCE-R006.1 | The end-to-end P1 test is planned. Its children `.1.1` and `.1.2` carry the shipped tests. |
| T-ARBORA-ACCEPTANCE-R006.1.1 | ARBORA-ACCEPTANCE-R006.1.1 | Test: `tests/scenarios/test_p1_closed_loop.py::test_retrieved_claim_changes_the_next_action` asserts that the with-claim and without-claim actions differ, and that an equal pair fails with `SCENARIO_ACTION_UNCHANGED`. |
| T-ARBORA-ACCEPTANCE-R006.1.2 | ARBORA-ACCEPTANCE-R006.1.2 | Test: `tests/scenarios/test_p1_closed_loop.py::test_trace_records_action_and_cites_claim` asserts the cited claim ID and a resolving decision record. |
| T-ARBORA-ACCEPTANCE-R006.1.3 | ARBORA-ACCEPTANCE-R006.1.3 | Test: `tests/scenarios/test_phase_gate.py::test_later_phase_scenario_refuses_until_p1_verified` asserts `PHASE_PREREQUISITE_UNVERIFIED` while a P1 row is open. `tests/scenarios/test_phase_gate.py::test_the_scenario_run_record_names_the_shape_the_pinned_engine_lacks` asserts that recording a run refuses on the pinned engine. |
| T-ARBORA-ACCEPTANCE-R006.2 | ARBORA-ACCEPTANCE-R006.2 | Test: `tests/scenarios/test_p2_reliable_loop.py::test_lineage_conflict_and_memory_lift`. |
| T-ARBORA-ACCEPTANCE-R006.3 | ARBORA-ACCEPTANCE-R006.3 | Test: `tests/scenarios/test_p3_multi_agent_boundaries.py::test_shared_state_under_policy_with_contradiction`. |
| T-ARBORA-ACCEPTANCE-R006.4 | ARBORA-ACCEPTANCE-R006.4 | Test: `tests/scenarios/test_p4_cross_modal_and_maintenance.py::test_one_plan_validation_and_decay`. |
| T-ARBORA-ACCEPTANCE-R006.8 | ARBORA-ACCEPTANCE-R006.8 | Test: `tests/scenarios/test_p5_vision_questions.py::test_web_and_messaging_return_the_same_cited_answer`. |

## Failure modes

| Row | Invalid input | Missing dependency | Concurrency or race | Partial failure | Retry and idempotency | Timeout or limit | Authz boundary | Upgrade, migration, rollback |
|---|---|---|---|---|---|---|---|---|
| `ARBORA-ACCEPTANCE-R001.1` | ARBORA-ACCEPTANCE-R001.1 (a missing or malformed file raises AcceptanceEvidenceError). | n/a: the script reads local files only. | n/a: one process reads each file once. | n/a: the script writes nothing. | n/a: the same files give the same report. | n/a: the script makes no network call. | n/a: the script reads no caller authority. | n/a: the status shape follows the spec standard. |
| `ARBORA-ACCEPTANCE-R002` | ARBORA-ACCEPTANCE-R002 (the same identity as the commit author raises). | ARBORA-ACCEPTANCE-R002 (a checker gap raises). | n/a: the check is a pure function. | n/a: the check writes nothing. | n/a: the same decision gives the same result. | n/a: the check makes no call. | ARBORA-ACCEPTANCE-R002 (the auditor must differ from the author). | n/a: the decision shape is code. |
| `ARBORA-ACCEPTANCE-R003` | ARBORA-ACCEPTANCE-R003 (a non-list input returns false). | n/a: the check reads only its two inputs. | n/a: the check is a pure function. | n/a: the check writes nothing. | ARBORA-ACCEPTANCE-R003 (a shrink or rewrite returns false). | n/a: the check makes no call. | n/a: the check reads no caller authority. | n/a: the evidence shape follows the spec standard. |
| `ARBORA-ACCEPTANCE-R004` | ARBORA-ACCEPTANCE-R004 (an entry without kind or commit is ignored). | ARBORA-ACCEPTANCE-R004 (no passing merged head reports merged_head missing). | n/a: one process reads each file once. | n/a: the script writes nothing. | n/a: the same files give the same report. | n/a: the script makes no network call. | n/a: the script reads no caller authority. | n/a: the status shape follows the spec standard. |
| `ARBORA-ACCEPTANCE-R005` | ARBORA-ACCEPTANCE-R001.1 (a malformed file raises AcceptanceEvidenceError). | n/a: discovery lists only files on disk. | n/a: one process reads each file once. | n/a: the script writes nothing. | ARBORA-ACCEPTANCE-R005 (sorted discovery gives a deterministic report). | n/a: the script makes no network call. | n/a: the script reads no caller authority. | n/a: the report line format is code. |
| `ARBORA-ACCEPTANCE-R006.1.1` | ARBORA-ACCEPTANCE-R006.1.1 (equal actions fail SCENARIO_ACTION_UNCHANGED). | ARBORA-ACCEPTANCE-R006.1.1 (a missing control run fails SCENARIO_CONTROL_MISSING). | n/a: each scenario runs on its own fresh store. | n/a: a failed check fails the whole scenario. | n/a: the scenario reruns on a fresh store. | n/a: pull-request scenarios finish within 5 minutes. | ARBORA-ACCEPTANCE-R006.1.3 (a later phase refuses until P1 is VERIFIED). | n/a: the ScenarioRun record shape is code. |
| `ARBORA-ACCEPTANCE-R006.1.2` | ARBORA-ACCEPTANCE-R006.1.2 (an uncited or unretrieved claim fails SCENARIO_ACTION_UNCITED). | ARBORA-ACCEPTANCE-R006.1.2 (an unresolved record fails DECISION_RECORD_MISSING). | n/a: each scenario runs on its own fresh store. | n/a: a failed check fails the whole scenario. | n/a: the scenario reruns on a fresh store. | n/a: pull-request scenarios finish within 5 minutes. | ARBORA-ACCEPTANCE-R006.1.3 (a later phase refuses until P1 is VERIFIED). | n/a: the ScenarioRun record shape is code. |
| `ARBORA-ACCEPTANCE-R006.1.3` | ARBORA-ACCEPTANCE-R006.1.3 (the refusal names every open P1 row). | ARBORA-ACCEPTANCE-R006.1.3 (no passed P1 run refuses). | n/a: the check reads one status snapshot. | n/a: the refusal starts nothing. | n/a: the same states give the same answer. | n/a: the check makes no call. | n/a: the check reads no caller authority. | n/a: the refusal body shape is code. |
| `ARBORA-ACCEPTANCE-R006.2` | ARBORA-ACCEPTANCE-R006.2 (a claim without lineage fails CLAIM_LINEAGE_MISSING). | ARBORA-ACCEPTANCE-R006.5 (a missing component fails with SCENARIO_STACK_INCOMPLETE). | n/a: each scenario runs on its own fresh store. | n/a: a failed check fails the whole scenario. | n/a: the scenario reruns on a fresh store. | n/a: pull-request scenarios finish within 5 minutes. | ARBORA-ACCEPTANCE-R006.1.3 (a later phase refuses until P1 is VERIFIED). | n/a: the ScenarioRun record shape is code. |
| `ARBORA-ACCEPTANCE-R006.3` | ARBORA-ACCEPTANCE-R006.3 (a visible restricted node fails RESTRICTED_NODE_VISIBLE). | ARBORA-ACCEPTANCE-R006.5 (a missing component fails with SCENARIO_STACK_INCOMPLETE). | n/a: each scenario runs on its own fresh store. | n/a: a failed check fails the whole scenario. | n/a: the scenario reruns on a fresh store. | n/a: pull-request scenarios finish within 5 minutes. | ARBORA-ACCEPTANCE-R006.1.3 (a later phase refuses until P1 is VERIFIED). | n/a: the ScenarioRun record shape is code. |
| `ARBORA-ACCEPTANCE-R006.4` | ARBORA-ACCEPTANCE-R006.4 (a split plan fails ONE_PLAN_VIOLATED). | ARBORA-ACCEPTANCE-R006.5 (a missing component fails with SCENARIO_STACK_INCOMPLETE). | n/a: each scenario runs on its own fresh store. | n/a: a failed check fails the whole scenario. | n/a: the scenario reruns on a fresh store. | n/a: pull-request scenarios finish within 5 minutes. | ARBORA-ACCEPTANCE-R006.1.3 (a later phase refuses until P1 is VERIFIED). | n/a: the ScenarioRun record shape is code. |
| `ARBORA-ACCEPTANCE-R006.5` | ARBORA-ACCEPTANCE-R006.5 (a missing component fails SCENARIO_STACK_INCOMPLETE and never skips). | ARBORA-ACCEPTANCE-R006.5 (a missing component fails SCENARIO_STACK_INCOMPLETE). | n/a: each fixture has its own temporary store. | n/a: a failed start fails the test. | n/a: each test starts a fresh stack. | ARBORA-ACCEPTANCE-R006.5 (scenarios .1 to .4 finish within 5 minutes). | n/a: the fixture uses the served authentication path. | n/a: the fixture reuses the shared served harness. |
| `ARBORA-ACCEPTANCE-R006.6` | n/a: the compose file is fixed text. | ARBORA-ACCEPTANCE-R006.6 (a stack not ready within 120 s fails the job). | n/a: each nightly run has its own stack. | n/a: the stack is removed with its volumes. | n/a: a rerun starts a fresh stack. | ARBORA-ACCEPTANCE-R006.6 (readiness is bounded by 120 s). | n/a: the stack credentials are disposable. | n/a: the stack uses the production images. |
| `ARBORA-ACCEPTANCE-R006.7` | ARBORA-ACCEPTANCE-R006.7 (a fact without provenance fails FACT_PROVENANCE_MISSING). | ARBORA-ACCEPTANCE-R006.5 (a missing component fails with SCENARIO_STACK_INCOMPLETE). | n/a: each scenario runs on its own fresh store. | n/a: a failed check fails the whole scenario. | n/a: the scenario reruns on a fresh store. | n/a: the nightly job owns the time limit. | ARBORA-ACCEPTANCE-R006.1.3 (a later phase refuses until P1 is VERIFIED). | n/a: the ScenarioRun record shape is code. |
| `ARBORA-ACCEPTANCE-R006.8` | ARBORA-ACCEPTANCE-R006.8 (differing answers fail CHANNEL_ANSWER_DIFFERS). | ARBORA-ACCEPTANCE-R006.5 (a missing component fails with SCENARIO_STACK_INCOMPLETE). | n/a: each scenario runs on its own fresh store. | n/a: a failed check fails the whole scenario. | n/a: the scenario reruns on a fresh store. | n/a: the nightly job owns the time limit. | ARBORA-ACCEPTANCE-R006.1.3 (a later phase refuses until P1 is VERIFIED). | n/a: the ScenarioRun record shape is code. |

## Row test entries

Each row and the test that proves it, as its Verification cell states.

- `ARBORA-ACCEPTANCE-R002`: `status.json`, `tests/test_check_acceptance_evidence.py::test_review_trail_refuses_same_identity_auditor`, `tests/test_check_acceptance_evidence.py::test_review_trail_refuses_when_checker_still_reports_gap`, `tests/test_check_acceptance_evidence.py::test_review_trail_accepts_distinct_auditor_with_no_gap`.
- `ARBORA-ACCEPTANCE-R005`: `status.json`, `tests/test_check_acceptance_evidence.py::test_main_discovery_mode_is_deterministic_across_runs`.
