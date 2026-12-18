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
- [ ] T9005 [US1] ARBORA-BUILTIN-R085 The network designer is a built-in agent that reads the design record and proposes approvals.
  - Files: `arbora/builtin_agents/catalog.json`, new: `arbora/prompts/builtin-network-designer.json`, `tests/builtin_agents/test_catalog.py`.
  - Types: one `BuiltinAgentSpec` entry with the existing fields (`agent_id`, `tier`, `role`, `mission`, `prompt_document`, `capability_requirements`, `triggers`, `guardrails`, `directory_evidence`); no new type.
  - Wire: n/a: the entry is catalog data read by the existing list operation. Wire change: no.
  - Refusal triggers: none, because the row refuses nothing (`Refuses: none.`).
  - Machine: n/a: the row holds no lifecycle and stores no state of its own
  - Storage: n/a: the row writes no record of its own Migration: none.
  - Flags: no feature flag and no setting; the code ships in every arbora build profile.
  - Semantics: concurrency: the catalog is immutable after load; idempotency: the registrar of R002 creates the library entry once per tenant and never rewrites it; durability: the entry is a graph record written by the registrar.
  - Limits: the catalog holds 18 agents and 20 template seeds after this row; `mission` at most 500 characters; at most 8 capability requirements.
  - Observability: the existing `builtin_agents_loaded` log line reports the count 18.
  - Security: the agent runs under the caller scope; it holds no scope of its own and the approvals it proposes need the approver role of the plan class; every graph read is tenant-scoped.
  - Out of scope: the design computation (the medulla network design spec), the approval operations (ARBORA-OPS-R943) and the connector tools that train or deploy a network.
  - Accept: `uv run pytest tests/builtin_agents/test_catalog.py -k test_the_network_designer_is_a_valid_tier_two_agent_with_a_served_prompt`.
  - Docs: n/a: the operation and its refusals are documented by the generated registry and these rows
