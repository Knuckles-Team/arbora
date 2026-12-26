# ARBORA-RELEASE — Implementation tasks

Governing [spec](spec.md) and [plan](plan.md). One task per row, producer first.

- [x] T001 [US1] ARBORA-RELEASE-R001.1 A version tag publishes the wheel and the sdist to PyPI with no manual approval.
- [x] T024 [US1] ARBORA-RELEASE-R001.2 Export the published base only from a real previous push; schedule, dispatch and tag runs set none.
- [x] T025 [US1] ARBORA-RELEASE-R001.3 Derive the install-smoke legs from the platforms the pinned engine publishes wheels for; no optional leg.
- [ ] T031 [US1] ARBORA-RELEASE-R001.4 Run the pull request tests job after the hooks job; prune the hook cache, rekey it, and save it from the pull request; run the full-suite gates job on GitHub-hosted ubuntu-latest.
- [ ] T036 [US1] ARBORA-RELEASE-R001.5 Run the engine-booting tests serially in a second step shared by CI and the local gate, and log each boot phase's time at debug level.
- [x] T002 [US1] ARBORA-RELEASE-R002 Gate every push on green local gates and run the static architecture tests on every pull request (`gate_release`, `scripts/pr_static_scope.py`); wire `gate_release` into `release-plan`.
- [x] T003 [US2] ARBORA-RELEASE-R003.1 Typed `ExitCriterionRow` and `ExitCriteriaMatrix` with `read_exit_criteria_matrix` and `audit_exit_criteria`, with refusal tests.
- [ ] T004 [US2] ARBORA-RELEASE-R003.2 Create `deploy/release/exit-criteria.json` with seven rows and the ingestion-receipts served test.
- [ ] T005 [US2] ARBORA-RELEASE-R003.3 Add the SPARQL and natural-language query-proof served test and matrix row.
- [x] T006 [US3] ARBORA-RELEASE-R003.4.1 A plan comes from the engine and is checked before its first step.
- [x] T007 [US3] ARBORA-RELEASE-R003.4.2 RETIRED: a caller no longer hands in a plan of its own.
- [ ] T008 [US3] ARBORA-RELEASE-R003.4.3 Keep the `meristem` and `medulla` floors in `pyproject.toml` and `uv.lock` at the first releases that serve `TaskPlan`.
- [ ] T009 [US3] ARBORA-RELEASE-R003.4.4 Pin the exported task-plan schema body, check it at start-up and publish it once per tenant.
- [ ] T010 [US3] ARBORA-RELEASE-R003.4.5 Governed fleet tools and caller in plan steps; supply the governed `ToolCaller`, keyed by record, task and call.
- [x] T011 [US3] ARBORA-RELEASE-R003.4.6 RETIRED: a caller no longer hands in a plan of its own.
- [ ] T012 [US3] ARBORA-RELEASE-R003.4.8 Return resolved arguments, results and outcome per step in the plan-run reply.
- [x] T013 [US3] ARBORA-RELEASE-R003.4.9 A stored process has the governed caller.
- [x] T014 [US3] ARBORA-RELEASE-R003.4.10 RETIRED: a caller no longer hands in a plan of its own.
- [x] T015 [US3] ARBORA-RELEASE-R003.4.11 Give served plan runs a replay owner (step effects keyed from the bound request identity).
- [ ] T016 [US4] ARBORA-RELEASE-R003.4.12 Bind idempotent active-child input to real owner targets, lifecycle and durable delivery receipts.
- [ ] T017 [US4] ARBORA-RELEASE-R003.4.13 Admit completed-child continuation with authorized history, fresh turn budgets and installed end-to-end evidence.
- [ ] T018 [US2] ARBORA-RELEASE-R003.5 Add the connector-certification served test and matrix row.
- [ ] T019 [US2] ARBORA-RELEASE-R003.6 Add the write-back receipt served test and matrix row.
- [ ] T020 [US2] ARBORA-RELEASE-R003.7 Add the browser-and-identity-provider login probe test and matrix row.
- [ ] T021 [US2] ARBORA-RELEASE-R003.8 Add the typed-abstention response test and matrix row.
- [ ] T022 [US2] ARBORA-RELEASE-R003.9 Add the fleet acceptance row: four checks per connector, reasoned skips only, one FAIL blocks promotion.
- [ ] T023 [US2] ARBORA-RELEASE-R003.10 Wire `plan_candidate` to audit the exit-criteria matrix against a junit report (`release-plan --junit`).
- [ ] T038 [US2] ARBORA-RELEASE-R003.11 Prove before each release that real connectors stay served through every restart.
- [x] T026 [US1] ARBORA-RELEASE-R003.4.14 RETIRED: no plan of the engine repeats a step for each item, and a caller no longer hands in a plan.
- [x] T027 [US1] ARBORA-RELEASE-R003.4.15 RETIRED: no plan of the engine repeats a step for each item, and a caller no longer hands in a plan.
- [x] T028 [US1] ARBORA-RELEASE-R003.4.16 RETIRED: no plan of the engine repeats a step for each item, and a caller no longer hands in a plan.
- [x] T029 [US1] ARBORA-RELEASE-R003.4.17 RETIRED: no plan of the engine repeats a step for each item, and a caller no longer hands in a plan.
- [ ] T030 [US1] ARBORA-RELEASE-R003.4.18 An invoke result carries its audit reference.
- [ ] T037 [US1] ARBORA-RELEASE-R001.6 Build the release through the shared reproducible-build step so the sdist rebuilds byte-identical.
