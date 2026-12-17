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
- [ ] T013 [P] [US4] ARBORA-BUILTIN-R010 Add the five capability classes to `ALLOWED_REQUIRES` and prove them.
- [ ] T014 [P] [US4] ARBORA-BUILTIN-R011 Author the `incident-investigator` catalog record and prompt document and prove its operations, sections and boundaries.
- [ ] T015 [P] [US4] ARBORA-BUILTIN-R012 Author the `research-loop` catalog record and prompt document and prove its operations, sections and boundaries.
- [ ] T016 [P] [US4] ARBORA-BUILTIN-R013 Author the `market-strategist` catalog record and prompt document and prove its operations, sections and boundaries.
- [ ] T017 [P] [US4] ARBORA-BUILTIN-R014 Author the `evolution-steward` catalog record and prompt document and prove its operations, sections and boundaries.
- [ ] T018 [P] [US4] ARBORA-BUILTIN-R015 Author the `access-steward` catalog record and prompt document and prove its operations, sections and boundaries.
- [ ] T019 [P] [US4] ARBORA-BUILTIN-R016 Author the `code-cartographer` catalog record and prompt document and prove its operations, sections and boundaries.
- [ ] T020 [P] [US4] ARBORA-BUILTIN-R021 Fleet Ops agent: usage and health guardian.
- [ ] T021 [P] [US4] ARBORA-BUILTIN-R022 Chief of Staff agent: one front door.
- [ ] T022 [P] [US4] ARBORA-BUILTIN-R023 Forge agent: agent builder.
- [ ] T023 [P] [US4] ARBORA-BUILTIN-R024 Context Steward agent: memory and privacy guard.
- [ ] T024 [P] [US4] ARBORA-BUILTIN-R025 Rebuild Kit agent: config backup and restore.
- [ ] T025 [P] [US4] ARBORA-BUILTIN-R026 Deal & Price Scout.
- [ ] T026 [P] [US4] ARBORA-BUILTIN-R027 Radar agent: news and topic briefing.
- [ ] T027 [P] [US4] ARBORA-BUILTIN-R028 Privacy Guardian.
- [ ] T028 [P] [US4] ARBORA-BUILTIN-R029 Inbox & Message Triage.
- [ ] T029 [P] [US4] ARBORA-BUILTIN-R030 Research Analyst.
- [ ] T030 [P] [US4] ARBORA-BUILTIN-R031 Studio agent: visual, video, 3D and content.
- [ ] T031 [P] [US4] ARBORA-BUILTIN-R032 Dev Copilot.
- [ ] T032 [P] [US4] ARBORA-BUILTIN-R033 Job Scout & Career Ops.
- [ ] T033 [P] [US4] ARBORA-BUILTIN-R034 Legal, Claims & Benefits Counsel.
- [ ] T034 [P] [US4] ARBORA-BUILTIN-R035 Money Sentinel.
- [ ] T035 [P] [US4] ARBORA-BUILTIN-R036 Life Admin & Household.
- [ ] T036 [P] [US4] ARBORA-BUILTIN-R037 Seller & Growth.
- [ ] T037 [P] [US4] ARBORA-BUILTIN-R040 Health & Fitness Coach template.
- [ ] T038 [P] [US4] ARBORA-BUILTIN-R041 Language Tutor template.
- [ ] T039 [P] [US4] ARBORA-BUILTIN-R042 Math Tutor template.
- [ ] T040 [P] [US4] ARBORA-BUILTIN-R043 Scripture Guide template.
- [ ] T041 [P] [US4] ARBORA-BUILTIN-R044 Daily Devotional template.
- [ ] T042 [P] [US4] ARBORA-BUILTIN-R045 Fishing Conditions Buddy template.
- [ ] T043 [P] [US4] ARBORA-BUILTIN-R046 Game Night Host template.
- [ ] T044 [P] [US4] ARBORA-BUILTIN-R047 Voice Clone Studio template.
- [ ] T045 [P] [US4] ARBORA-BUILTIN-R048 Deepfake & Voice-Clone Defense template.
- [ ] T046 [P] [US4] ARBORA-BUILTIN-R049 Media Wiki Keeper template.
- [ ] T047 [P] [US4] ARBORA-BUILTIN-R050 Settlement & Payout Finder template.
- [ ] T048 [P] [US4] ARBORA-BUILTIN-R051 Benefits Navigator template.
- [ ] T049 [P] [US4] ARBORA-BUILTIN-R052 Auto Claim Helper template.
- [ ] T050 [P] [US4] ARBORA-BUILTIN-R053 Bill Advocate template.
- [ ] T051 [P] [US4] ARBORA-BUILTIN-R054 Civic & Utility Reporter template.
- [ ] T052 [P] [US4] ARBORA-BUILTIN-R055 Family Meal Planner template.
- [ ] T053 [P] [US4] ARBORA-BUILTIN-R056 Travel Concierge template.
- [ ] T054 [P] [US4] ARBORA-BUILTIN-R057 Resume Builder template.
- [ ] T055 [P] [US4] ARBORA-BUILTIN-R058 Small Business Bookkeeper template.
- [ ] T056 [P] [US4] ARBORA-BUILTIN-R059 Devil's Advocate template.
