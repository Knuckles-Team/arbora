# ARBORA-ACCEPTANCE — Implementation tasks

Governing spec: [spec.md](spec.md). Design: [plan.md](plan.md).

- Inventory `scripts/check_public_specs.py`'s existing evidence schema and structural validation to avoid duplicating its authority.
- [x] T001 ARBORA-ACCEPTANCE-R001.1 implement the typed `EvidenceRecord`/`RequirementGap` model and `gaps_for_status`/`load_status` functions plus the standalone CLI entry point in `scripts/check_acceptance_evidence.py`.
- [x] T002 ARBORA-ACCEPTANCE-R001.1 add the refusal test for a missing/malformed `status.json` alongside the gap-detection unit tests in `tests/test_check_acceptance_evidence.py`.
- [ ] T003 ARBORA-ACCEPTANCE-R002 wire an auditor-identity check (reviewer distinct from the `merged_head` commit author) into the review/merge convention for an `acceptance_state` change.
- [x] T004 ARBORA-ACCEPTANCE-R003 add the append-only regression test comparing two revisions of a `status.json`.
- [x] T005 ARBORA-ACCEPTANCE-R004 extend the fixture suite with the stale-operational-evidence case once R001.1 lands.
- [x] T006 ARBORA-ACCEPTANCE-R005 wire the checker into the repository's pre-commit/CI spec-check group as an informational (non-blocking) worklist report.
- Run focused tests and `scripts/check_public_specs.py`; capture exact revision and results in `status.json`.
- [ ] T007 ARBORA-ACCEPTANCE-R002 Review evidence and change `acceptance_state` only after required gates and the distinct-auditor review in .

## Decomposition children (tracked)

- **ARBORA-ACCEPTANCE-R001:** Typed acceptance-evidence model and freeze-gap checker
- **ARBORA-ACCEPTANCE-R001:** Typed acceptance-evidence model and freeze-gap checker
- [ ] T008 ARBORA-ACCEPTANCE-R001 Typed acceptance-evidence model and freeze-gap checker.
- [ ] T009 ARBORA-ACCEPTANCE-R006 Concept-proof scenarios define done for each delivery phase (rollup).
- [ ] T010 ARBORA-ACCEPTANCE-R006.1 P1 scenario: the minimal closed loop on one node.
- [ ] T018 ARBORA-ACCEPTANCE-R006.1.1 P1 counterfactual control: the retrieved claim changes the next action.
- [ ] T019 ARBORA-ACCEPTANCE-R006.1.2 P1 decision provenance: the run trace records the action and the claim that caused it.
- [ ] T020 ARBORA-ACCEPTANCE-R006.1.3 P1 is the gate: no later phase is delivered before P1 is VERIFIED.
- [ ] T011 ARBORA-ACCEPTANCE-R006.2 P2 scenario: the loop is reliable and inspectable.
- [ ] T012 ARBORA-ACCEPTANCE-R006.3 P3 scenario: boundaries hold with several agents.
- [ ] T013 ARBORA-ACCEPTANCE-R006.4 P4 scenario: the cross-modal bet and memory maintenance.
- [ ] T014 ARBORA-ACCEPTANCE-R006.5 Scenarios run in process on every pull request.
- [ ] T015 ARBORA-ACCEPTANCE-R006.6 An ephemeral deployed stack validates the scenarios nightly.
- [ ] T016 ARBORA-ACCEPTANCE-R006.7 P5 scenario: answers across connectors and across virtual graphs.
- [ ] T017 [US2] ARBORA-ACCEPTANCE-R006.8 Final program scenario: vision questions are answered through the web UI and a messaging channel.
- [ ] T9004 [US1] ARBORA-ACCEPTANCE-R006.9 Scenario: reasoning over any data through the served door.
  - Files: new: `tests/scenarios/test_reasoning_any_data.py`, new: `tests/scenarios/reasoning_support.py`, new: `tests/scenarios/fixtures/reasoning/question.json`, new: `tests/scenarios/fixtures/reasoning/allergen_food.sql`, new: `tests/scenarios/fixtures/reasoning/allergen_food.r2rml.ttl`, new: `tests/scenarios/fixtures/reasoning/recipe_records.json`, new: `tests/scenarios/fixtures/reasoning/allergens.ttl`, new: `tests/scenarios/fixtures/reasoning/digests.json`.
  - Types: `load_fixture_set(root) -> FixtureSet` (`FixtureSet`: `question: dict`, `files: dict[str, bytes]`, `digests: dict[str, str]`), the constant `DIGESTS_SHA256: str` and `verify_digests(fixture_set) -> None` in `tests/scenarios/reasoning_support.py`.
  - Wire: n/a: the test uses existing served operations only. Wire change: no.
  - Refusal triggers: SCENARIO_FIXTURE_DIGEST_MISMATCH: the SHA-256 of a fixture file under `tests/scenarios/fixtures/reasoning/` differs from the digest recorded for it in `digests.json`, a listed file is missing, or the SHA-256 of `digests.json` differs from `DIGESTS_SHA256`; the scenario fails before any call (declared in `tests/scenarios/reasoning_support.py`)
  - Machine: n/a: the row holds no lifecycle and stores no state of its own
  - Storage: n/a: the row writes no record of its own Migration: none.
  - Flags: no feature flag and no setting; the code ships in every arbora build profile.
  - Semantics: concurrency: one client, one stack; idempotency: a rerun registers the same view and ingests the same records, so a second run reaches the same answer; durability: the answer is read after every write call returns.
  - Limits: 5 fixture files and their `digests.json`; the question returns at most 10 rows; the whole scenario has a 300 s deadline.
  - Observability: the `ScenarioRun` record holds the verdict, the phase `release` and the commit; the test logs each call as `scenario_step` with the operation id.
  - Security: the scenario principal holds `federation:admin`, `graph:write`, `reasoning:run` and `kg:read` in one tenant named `scenario`; the graph and the view belong to that tenant only.
  - Out of scope: the engine methods themselves (MEDULLA-CQ-XSRC-R051.2), the fixture authoring (MEDULLA-CQ-XSRC-R051.1) and any answer from a source the caller cannot read.
  - Accept: `uv run pytest tests/scenarios/test_reasoning_any_data.py -k test_reasoning_over_any_data_answers_peanut_recipes_and_explains_the_first_row`.
  - Docs: n/a: the operation and its refusals are documented by the generated registry and these rows
- [ ] T9570 [US1] ARBORA-ACCEPTANCE-R007 Run every use case of the catalogue through the real way.
- [ ] T9709 [US1] ARBORA-ACCEPTANCE-R007.1 A case passes only when its own agents did it, by its name and by the plain question. Bound to tests/scenarios/test_use_case_judge.py::test_a_right_answer_without_its_agents_does_not_pass. Size: M, 1 PR, 8 hours.
- [ ] T9710 [US1] ARBORA-ACCEPTANCE-R007.2 The same case gives the same result at every door. Bound to tests/scenarios/test_every_door.py::test_a_use_case_has_the_same_verdict_at_every_door. Size: M, 2 PRs, 12 hours.
  - Files: new: `tests/scenarios/test_use_cases.py`, new: `tests/scenarios/use_case_support.py`, new: `tests/scenarios/fixtures/use_cases/catalogue.json`.
  - Outcome: The suite must run each case that works today and compare the calls, the approvals, the answer and the record of the run.
  - Refusal triggers: USE_CASE_NAME_UNKNOWN: a case names a connector, an agent or a tool that the installation does not serve (declared in `tests/scenarios/use_case_support.py`).
  - Accept: `pytest tests/scenarios/test_use_cases.py -q`.
- [ ] T9711 [US1] ARBORA-ACCEPTANCE-R007.13 One table says what each front door can do, and a gap has a reason. Size: M, 1 PR, 6 hours.
  - Files: new: `tests/scenarios/test_door_coverage.py`.
  - Outcome: Each function must be at every front door that can show it, or have its reason.
  - Refusal triggers: n/a: the row states no refusal.
  - Accept: `tests/scenarios/test_door_coverage.py::test_a_function_without_a_door_or_a_reason_fails`.
