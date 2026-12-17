# ARBORA-BUILTIN — Implementation tasks

Governing spec: [spec.md](spec.md). Design: [plan.md](plan.md). Rows: [requirements.md](requirements.md).

Each task line reads `- [ ] T001 [P] [US1] <ID>-R012.4 description`. The task number and the row ID are required.
`[P]` marks a task that may run in parallel. `[US1]` names the user story. Order tasks producer first.

- [ ] T001 [US1] ARBORA-BUILTIN-R001 Inventory the existing owners: `default_agent.py` registration, `agent_library.py` public helpers, the `prompts/` document form and the `registry_factory` import list.
- [ ] T002 [P] [US1] ARBORA-BUILTIN-R001 Author `arbora/builtin_agents/catalog.json` (17 agents, 20 templates, directory provenance) and `catalog.py` with the frozen records and import-time validation.
- [ ] T003 [P] [US2] ARBORA-BUILTIN-R004 Author the 17 `arbora/prompts/builtin-<agent_id>.json` documents; update `EXPECTED_GROUPS` in `tests/test_installed_content.py`.
- [ ] T004 [US1] ARBORA-BUILTIN-R002 Implement `arbora/api/domain/agent_host/builtin_agent.py::BuiltinAgentRegistrar` over `current_entry` and `publish_entry`, mirroring `DefaultAgentDefinition.item()`.
- [ ] T005 [US3] ARBORA-BUILTIN-R002 Prove idempotency, operator-entry precedence and single-agent ensure against the `FakeLibrary` double.
- [ ] T006 [US1] ARBORA-BUILTIN-R003 Bind the registrar in `arbora/mcp_server/server.py` and add the additive ensure-on-name branch to `run_agent_name`.
- [ ] T007 [US1] ARBORA-BUILTIN-R003 Prove the run gate: named catalog agent ensured, unknown name untouched, absent binding unchanged.
- [ ] T008 [P] [US4] ARBORA-BUILTIN-R004 Prove every prompt document: topic, tags, identity, directive tool mention and the served count.
- [ ] T009 [P] [US2] ARBORA-BUILTIN-R005 Add `arbora/api/ops/builtin_agents.py` with `builtin.agents.list` and import it in `registry_factory.py`.
- [ ] T010 [US2] ARBORA-BUILTIN-R005 Prove the served read: registry declaration, tier filter, params refusal.
- [ ] T011 [US1] ARBORA-BUILTIN-R001 Run the focused pytest set, the pre-commit files run and the spec hook; fix every finding.
- [ ] T012 [US1] ARBORA-BUILTIN-R001 Land: topic branch in the dedicated worktree, explicit-path commits with `Spec:` trailers, push, open the PR.
- [ ] T013 [US1] ARBORA-BUILTIN-R006 Deliver the infrastructure built-in agent: catalog entry, graph record and served prompt document in the existing built-in shapes.
- [ ] T014 [US1] ARBORA-BUILTIN-R007 Deliver the training-loop binding: eval runs feed the engine optimisation job; the prompt revision lands through the catalog cut.
- [ ] T015 [US1] ARBORA-BUILTIN-R008 Add the fitness-coach catalog entry, its prompt document and the two plan journeys. Bound to tests/builtin_agents/test_catalog.py::test_the_fitness_coach_is_a_catalog_entry_with_a_served_prompt.
- [ ] T029 [P] [US4] ARBORA-BUILTIN-R010 Add the five capability classes to `ALLOWED_REQUIRES` and prove them.
- [ ] T030 [P] [US4] ARBORA-BUILTIN-R011 Author the `incident-investigator` catalog record and prompt document and prove its operations, sections and boundaries.
- [ ] T031 [P] [US4] ARBORA-BUILTIN-R012 Author the `research-loop` catalog record and prompt document and prove its operations, sections and boundaries.
- [ ] T016 [P] [US4] ARBORA-BUILTIN-R013 Author the `market-strategist` catalog record and prompt document and prove its operations, sections and boundaries.
- [ ] T017 [P] [US4] ARBORA-BUILTIN-R014 Author the `evolution-steward` catalog record and prompt document and prove its operations, sections and boundaries.
- [ ] T018 [P] [US4] ARBORA-BUILTIN-R015 Author the `access-steward` catalog record and prompt document and prove its operations, sections and boundaries.
- [ ] T019 [P] [US4] ARBORA-BUILTIN-R016 Author the `code-cartographer` catalog record and prompt document and prove its operations, sections and boundaries.
- [ ] T020 [P] [US4] ARBORA-BUILTIN-R017 Offer a built-in agent exactly when its capabilities have providers.
- [ ] T021 [P] [US4] ARBORA-BUILTIN-R018 Specify the household planner.
- [ ] T022 [P] [US4] ARBORA-BUILTIN-R019 Specify the compliance evidence agent.
- [ ] T023 [P] [US4] ARBORA-BUILTIN-R020 Specify the formal-proof assistant.
- [ ] T024 [P] [US4] ARBORA-BUILTIN-R070 Provide the marketplace capability.
- [ ] T025 [P] [US4] ARBORA-BUILTIN-R071 Provide the maps capability.
- [ ] T026 [P] [US4] ARBORA-BUILTIN-R072 Provide the image and video generation capabilities.
- [ ] T027 [P] [US4] ARBORA-BUILTIN-R073 Provide the voice capability.
- [ ] T028 [P] [US4] ARBORA-BUILTIN-R074 Restore the privacy guardian when a provider can file removal forms.
