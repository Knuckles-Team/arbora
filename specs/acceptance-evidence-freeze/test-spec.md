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
| T-ARBORA-ACCEPTANCE-R006.1 | ARBORA-ACCEPTANCE-R006.1 | Test: `tests/scenarios/test_p1_closed_loop.py::test_write_retrieve_under_policy_and_trace` runs arbora, a loopback medulla server and an in-process meristem run. |
| T-ARBORA-ACCEPTANCE-R006.1.1 | ARBORA-ACCEPTANCE-R006.1.1 | Test: `tests/scenarios/test_p1_closed_loop.py::test_retrieved_claim_changes_the_next_action` asserts that the with-claim and without-claim actions differ, and that an equal pair fails with `SCENARIO_ACTION_UNCHANGED`. |
| T-ARBORA-ACCEPTANCE-R006.1.2 | ARBORA-ACCEPTANCE-R006.1.2 | Test: `tests/scenarios/test_p1_closed_loop.py::test_trace_records_action_and_cites_claim` asserts the cited claim ID and a resolving decision record. |
| T-ARBORA-ACCEPTANCE-R006.1.3 | ARBORA-ACCEPTANCE-R006.1.3 | Test: `tests/scenarios/test_phase_gate.py::test_later_phase_scenario_refuses_until_p1_verified` asserts `PHASE_PREREQUISITE_UNVERIFIED` while a P1 row is open. |
| T-ARBORA-ACCEPTANCE-R006.2 | ARBORA-ACCEPTANCE-R006.2 | Test: `tests/scenarios/test_p2_reliable_loop.py::test_lineage_conflict_and_memory_lift`. |
| T-ARBORA-ACCEPTANCE-R006.3 | ARBORA-ACCEPTANCE-R006.3 | Test: `tests/scenarios/test_p3_multi_agent_boundaries.py::test_shared_state_under_policy_with_contradiction`. |
| T-ARBORA-ACCEPTANCE-R006.4 | ARBORA-ACCEPTANCE-R006.4 | Test: `tests/scenarios/test_p4_cross_modal_and_maintenance.py::test_one_plan_validation_and_decay`. |
| T-ARBORA-ACCEPTANCE-R006.8 | ARBORA-ACCEPTANCE-R006.8 | Test: `tests/scenarios/test_p5_vision_questions.py::test_web_and_messaging_return_the_same_cited_answer`. |

## Owner rows filed for the 3.3.7 seams

Each entry names the test that proves the row Outcome.

- `ARBORA-ACCEPTANCE-R006.9`: `tests/scenarios/test_reasoning_any_data.py::test_reasoning_over_any_data_answers_peanut_recipes_and_explains_the_first_row` (new: `tests/scenarios/test_reasoning_any_data.py`) (L4, planned) proves the Outcome.
  - Tests: `tests/scenarios/test_reasoning_any_data.py::test_reasoning_over_any_data_answers_peanut_recipes_and_explains_the_first_row`
  - Fixture: `reasoning_fixture_set`, the five files with their digests recorded in `digests.json`; one SQL table `allergen_food`, one R2RML mapping, 12 recipe records and one allergen ontology.
  - Asserts: the answer rows include the recipe id named in `question.json`; `meta.answer_ref` is present; the explanation has at least one rule id with an allowed prefix and one source of kind `virtual_row`; every `write` and `manage` call went through preview then execute.
  - Negative: a fixture file altered by one byte fails with SCENARIO_FIXTURE_DIGEST_MISMATCH before any call, and so does an altered `digests.json`; with the schema detached the answer is empty and the scenario fails.

- `ARBORA-ACCEPTANCE-R007`: `tests/scenarios/test_use_cases.py` (L5) proves the Outcome. `tests/scenarios/test_use_case_judge.py` (L1) proves that the judge fails each invented run without the facts, and `tests/scenarios/test_use_case_catalogue.py` (L1) proves the same for the steps of every case. `tests/scenarios/test_use_case_acts.py` (L1) proves that another act than the one of the case is refused by the person and by the judge. Each act step first waits at its question. The time of each call shows that it reached its system only after the approval, and once.
- `ARBORA-ACCEPTANCE-R007.1`: L1 `tests/scenarios/test_use_case_judge.py::test_a_right_answer_without_its_agents_does_not_pass` (planned).
- `ARBORA-ACCEPTANCE-R007.2`: L5 `tests/scenarios/test_every_door.py::test_a_use_case_has_the_same_verdict_at_every_door` (planned).
- `ARBORA-ACCEPTANCE-R007.3`: L3 `tests/scenarios/test_door_coverage.py::test_a_function_without_a_door_or_a_reason_fails` (planned).

## Failure modes

| Row | Invalid input | Missing dependency | Concurrency or race | Partial failure | Retry and idempotency | Timeout or limit | Authz boundary | Upgrade, migration, rollback |
|---|---|---|---|---|---|---|---|---|
| `ARBORA-ACCEPTANCE-R006.9` | ARBORA-ACCEPTANCE-R006.9 | n/a: covered by the dependency rows | ARBORA-ACCEPTANCE-R006.9 | n/a: the row reports the engine or connector answer unchanged | ARBORA-ACCEPTANCE-R006.9 | n/a: bounded by the limits of the row | ARBORA-ACCEPTANCE-R006.9 | n/a: no stored format of arbora changes |
| `ARBORA-ACCEPTANCE-R007` | ARBORA-ACCEPTANCE-R007 (an unknown agent or tool fails with its name) | ARBORA-ACCEPTANCE-R007 (a connector that does not start fails its cases by name) | ARBORA-ACCEPTANCE-R007 (all cases run at once and share the places) | ARBORA-ACCEPTANCE-R007 (a refused act step leaves the system unchanged) | ARBORA-ACCEPTANCE-R007 (a call that is confirmed twice reaches the system once) | n/a: each run has the limits of every run | ARBORA-ACCEPTANCE-R007 (without the approval no act step runs) | n/a: the suite stores nothing |
| `ARBORA-ACCEPTANCE-R007.1` | ARBORA-ACCEPTANCE-R007.1 (an agent that is not in the case fails it, planned) | ARBORA-ACCEPTANCE-R007.1 (unreadable records fail the case, planned) | n/a: each case is judged alone | n/a: the suite stores nothing | n/a: the suite stores nothing | n/a: no new limit | n/a: the rights are those of each run | n/a: the suite stores nothing |
| `ARBORA-ACCEPTANCE-R007.2` | ARBORA-ACCEPTANCE-R007.2 (a door that starts no run fails by its name, planned) | ARBORA-ACCEPTANCE-R007.2 (a door that does not start is named, planned) | n/a: each door runs alone | n/a: the suite stores nothing | n/a: the suite stores nothing | n/a: each run has the limits of every run | ARBORA-ACCEPTANCE-R007.2 (without the approval no act runs at any door, planned) | n/a: the suite stores nothing |
| `ARBORA-ACCEPTANCE-R007.3` | ARBORA-ACCEPTANCE-R007.3 (a file that names an unknown operation fails, planned) | ARBORA-ACCEPTANCE-R007.3 (a front end without a file is named, planned) | n/a: a read | n/a: nothing is written | n/a: a read | n/a: a local read | n/a: no person is involved | ARBORA-ACCEPTANCE-R007.3 (a file of an older release is named, planned) |
