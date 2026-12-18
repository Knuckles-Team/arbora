# ARBORA-DEPLOY research

## The endpoint transition preview and the admin effect (ARBORA-DEPLOY-R604.4)

- Unknown: how `inventory.endpoints.transition` returns its own preview, and which effect class it carries.
- Finding: the invoke pipeline answers every plan-gated call with the generic plan reference before the handler runs, so a handler cannot add the current state, next state, violations and digest to that answer. The effect authority rule also requires the console confirmation for an `admin` effect, and the operator command has no console surface.
- Decision: the transition has effect `write` with `confirm=PLAN`. The preview is a read: `inventory.endpoints.check` given the host, service and event returns it, and its `inventory_digest` is a parameter of the transition, so the plan seals the digest the operator saw. The effect journal owns replay by idempotency key.
- Decision: a transition refuses `ROUTING_RULE_BROKEN` only for violations the file did not already carry, so a file with an older violation can still move unrelated entries.

## The sandbox child environment (ARBORA-DEPLOY-R019.5)

- Unknown: whether scrubbing only the demo flag keeps credentials out of a sandbox child.
- Finding: the child inherited the whole environment of the parent, so any credential, token or client secret set in the operator's shell reached a no-auth process.
- Decision: the child environment is an allow-list of declared names read through the settings accessor, plus the rendered profile, and nothing else. A deny-list by name pattern was rejected because it passes every credential whose name it does not anticipate. The rule is stated in R019.5, which already owns the isolation of the sandbox.

## Grounding

- Doctor checks: `arbora/deployment/doctor.py:497` (`CHECKS`) and `arbora/deployment/doctor.py:960` (`main`), rows `ARBORA-DEPLOY-R003` and `ARBORA-DEPLOY-R007.6`.
- Release canary: `arbora/deployment/release_canary.py:111` (`main`), row `ARBORA-DEPLOY-R007.5`.
- Digest checker: `arbora/api/domain/deployment/image_digests.py:263` (`check_file`) and `arbora/api/domain/deployment/image_digests.py:297` (`check_paths`), row `ARBORA-DEPLOY-R017.18`.
- Artifact digests: `arbora/api/domain/deployment/artifacts.py:92` (`verify_digests`), rows `ARBORA-DEPLOY-R001` and `ARBORA-DEPLOY-R017.16`.
- Placement: `arbora/api/domain/deployment/placement.py:94` (`ask_placement`) and `arbora/api/ops/deploy.py:125` (`handle_placement_plan`), row `ARBORA-DEPLOY-R017.1`.
- Apply: `arbora/api/ops/deploy.py:211` (`handle_placement_apply`) and `arbora/api/domain/deployment/assembly.py:201` (`run_confirmed_steps`), rows `ARBORA-DEPLOY-R013.5` and `ARBORA-DEPLOY-R017.21`.
- Component choices: `arbora/deployment/component_choices.py:112` (`build_inventory`), row `ARBORA-DEPLOY-R013.2`.
- Engine endpoint: `arbora/mcp_server/composition.py:85` (`parse_engine_endpoint`) and `arbora/mcp_server/composition.py:165` (`probe_engine`), rows `ARBORA-DEPLOY-R018.1` and `ARBORA-DEPLOY-R018.2`.
- Local engine start: `arbora/mcp_server/composition.py:499` (`ensure_local_engine`), row `ARBORA-DEPLOY-R018.3`.
- Engine pool: `arbora/mcp_server/served_engine.py:454` (`_build_process_pool`), row `ARBORA-DEPLOY-R018.9`.
- Engine lock: `arbora/deployment/engine_lock.py:74` (`engine_lock_path`), row `ARBORA-DEPLOY-R600.5`.
- Ontology import: `arbora/api/ops/deploy.py:329` (`handle_ontology_import`), row `ARBORA-DEPLOY-R009.3`.
- Promotion: `arbora/api/ops/promote.py:133` (`handle_promotion_plan`) and `arbora/api/ops/promote.py:209` (`handle_promotion_apply`), rows `ARBORA-DEPLOY-R017.22` and `ARBORA-DEPLOY-R017.23`.
- Registry delivery: `arbora/deployment/production_ops.py:51` (`deliver_registry_manifest`), row `ARBORA-DEPLOY-R021`.
- Sandbox: `arbora/deployment/sandbox.py:112` (`child_environment`), `arbora/deployment/sandbox.py:225` (`bind_plan`) and `arbora/deployment/sandbox_run.py:83` (`transition`), rows `ARBORA-DEPLOY-R019.5` and `ARBORA-DEPLOY-R019.6`.
- Endpoint machine: `arbora/core/service_endpoints.py:257` (`routing_violations`) and `arbora/api/ops/inventory.py:190` (`handle_endpoint_transition`), rows `ARBORA-DEPLOY-R604.3` and `ARBORA-DEPLOY-R604.4`.
- Cross-repo rows: the engine rows, for example `MEDULLA-PLACEMENT-R001.12`, and the connector rows, for example `SCION-CONNECTOR-CONTROL-R932`, exist in the index.

## Assumptions

- A-1: The endpoint transition preview is a read. Status: decided D-6. Decision: `inventory.endpoints.check` returns the preview, and the transition seals its digest.
- A-2: A sandbox child must not inherit credentials. Status: resolved-by-fact `arbora/deployment/sandbox.py:112`. Decision: the child environment is an allow-list of declared names.
- A-3: The engine owns the placement decision and its graph. Status: resolved-by-fact `arbora/api/domain/deployment/placement.py:94`. Decision: Arbora sends one `Decide` and stores no decision.
- A-4: One engine serves every process of a host. Status: resolved-by-fact `arbora/mcp_server/composition.py:499`. Decision: a process starts the engine only when the probe finds it absent.

## Gap sweep

- crud: ARBORA-DEPLOY-R013.2
- consumers: ARBORA-DEPLOY-R013.6
- config: ARBORA-DEPLOY-R009.1
- docs: ARBORA-DEPLOY-R010.3
- observability: ARBORA-DEPLOY-R600.5
- security-privacy: ARBORA-DEPLOY-R013.7
- performance: ARBORA-DEPLOY-R009.2.1
- deploy: ARBORA-DEPLOY-R017.19
- non-goals: n/a: Arbora stores no placement decision and no graph, because the engine owns both

## Contradictions

- same-repo: C-1 to C-14 below.
- cross-repo-index: none found. Every cited row of another repository exists in the index.
- constitution: none found. The deploy, promotion and inventory operations are served from the registry, and the engine decides.
- ecosystem-boundaries: none found. Arbora owns its deployment commands and served operations, and the engine owns decisions.
- C-1: `ARBORA-DEPLOY-R001` and `ARBORA-DEPLOY-R017.16` expect a digest check at apply, but no caller runs `verify_digests`. Resolution: decided D-3.
- C-2: `ARBORA-DEPLOY-R004` expects the type check on push, but the `mypy-env` hook runs only at the manual stage. Resolution: decided D-3.
- C-3: `ARBORA-DEPLOY-R005`, `ARBORA-DEPLOY-R006` and `ARBORA-DEPLOY-R014` state package names and version ranges that `pyproject.toml` no longer holds. Resolution: decided D-3.
- C-4: `ARBORA-DEPLOY-R007.5` names `arbora-release-canary`, but the canary checks only `arbora` and `arbora-doctor`. Resolution: decided D-3.
- C-5: `ARBORA-DEPLOY-R009.1` names one settings module, but two modules define `HostingDeploymentSettings` with different defaults. Resolution: decided D-3.
- C-6: `ARBORA-DEPLOY-R009.4` names `CONFIG_SET_DENIED`, but a denied set returns `policy_denied` with `applied` false. Resolution: decided D-3.
- C-7: `ARBORA-DEPLOY-R017.5` names three cause codes that appear only inside a top-level `UNAVAILABLE` refusal. Resolution: decided D-2.
- C-8: `ARBORA-DEPLOY-R018.6` accepts an `https://` engine, but the parser refuses it as `ENGINE_ENDPOINT_MALFORMED`. Resolution: decided D-3.
- C-9: `ARBORA-DEPLOY-R018.7` attaches a reused engine through `ensure_local_engine`, but the pool calls `attach_reused_engine` directly. Resolution: decided D-3.
- C-10: `ARBORA-DEPLOY-R019.2`, `ARBORA-DEPLOY-R019.4` and `ARBORA-DEPLOY-R019.7` describe the lock reader, the shared refusal printer and an overstory start, which the sandbox lacks. Resolution: decided D-3.
- C-11: `ARBORA-DEPLOY-R017.23` names a source environment and one outcome in the deploy record, which it lacks. Resolution: decided D-3.
- C-12: `ARBORA-DEPLOY-R604.3` says broken rules refuse, but `routing_violations` returns them as violation codes. Resolution: decided D-3.
- C-13: `ARBORA-DEPLOY-R019.9` and `ARBORA-DEPLOY-R602.6` have no code in this repository yet. Resolution: decided D-4.
- C-14: Several rows cited moved files and renamed functions, for example `ARBORA-DEPLOY-R017.2` and `ARBORA-DEPLOY-R018.5`. Resolution: decided D-5.

## Alternatives

- Rewrite each row to match the code. Rejected: that changes the specified behaviour, so each gap is a contradiction instead.
- A deny-list of credential names for the sandbox child. Rejected: it passes every credential whose name it does not anticipate.
- An Arbora planner for placement. Rejected: the engine owns decisions, and Arbora holds no policy table.
- Delete the names of missing test files. Rejected: the bound test name is the contract a later change must meet.

## Decisions

- D-1: Clauses follow the code. A `Refuses:` clause lists the codes the cited code returns, including codes the row prose does not name.
- D-2: The readiness pattern needs an underscore in each code. A row that refuses only a single-word code, such as `UNAVAILABLE`, says `Refuses: none.` It names that code in its Outcome and failure-mode cells.
- D-3: A row keeps its specified behaviour where the code differs. Its clauses state the code behaviour, and the computed status shows the gap.
- D-4: A row with no code yet has clauses from its row text.
- D-5: Stale paths and function names were corrected from the code. Examples are `arbora/api/domain/deployment/`, `_build_process_pool` and `_teardown`.
- D-6: The endpoint transition has effect `write` with plan confirmation, and the check operation returns its preview.

## Review

- Author: spec-readiness author agent ARB-C
- Reviewer: spec-readiness reviewer agent REV-PD
- Hand-checked rows: ARBORA-DEPLOY-R001, R004, R005, R006, R007.1, R007.3, R007.5, R007.6, R009, R009.1, R009.4, R010, R010.1, R010.2, R010.3, R012, R014, R017.4, R017.5, R017.6, R017.8, R017.9, R017.12, R017.15, R017.16, R017.19, R017.22, R018.1, R018.3, R018.5, R018.6, R018.7, R018.8, R018.9, R019.3, R019.5, R019.6, R019.9, R019.10, R021, R022, R600.4, R604.1, R604.3, R604.4, R604.5, R604.6, R604.7 (each ARBORA-DEPLOY-). Every code in a Refuses clause was grepped in the package or its tests.
- R-1: Eight bound test names in R005, R009, R010, R010.1, R019.3 and R604.4 did not exist in the cited files (for example `..._reference_agent_webui` and `..._agent_utilities_config_internals`), and R019.3 bound only a no-refusal test. Closed by: ARBORA-DEPLOY-R005 (names corrected to the real tests; missing ones marked planned in R010 and R604.4; R019.3 now cites the refusal test)
- R-2: `(planned)` stayed on tests that already exist (for example R009.2.2, R010.2, R010.3, R017.17, R019.1). Closed by: ARBORA-DEPLOY-R010.2 (marker removed wherever the test function exists)
- R-3: R017.16 named a `verify` step as its Trigger, but no apply step calls `digest_check_decision`, so the Trigger starts nothing. Closed by: ARBORA-DEPLOY-R017.16 (Trigger now states a direct call and that no apply step calls it) | decided D-3
- R-4: R019.10 said teardown deletes only the sandbox directory, but `_teardown` removes the store, `sandbox.json` and the run state file. Closed by: ARBORA-DEPLOY-R019.10 (Writes clause and the `_teardown` planned marker corrected)
- R-5: R010.1 names `SKILL_SECTION_MISSING`, but no module emits it; only the test helper `missing_sections` fails on it. Closed by: ARBORA-DEPLOY-R010.1 (Test cell states this and adds the removed-section test)
- R-6: The author claim that R021 omits `REGISTRY_SOURCE_MISSING` from Refuses is false; the row lists it and `deliver_registry_manifest` raises it. Closed by: ARBORA-DEPLOY-R021 (row kept as written)
- R-7: `SANDBOX_PRINCIPAL_DUPLICATE` (raised by `up`) and `SANDBOX_PRINCIPAL_NOT_LOOPBACK` (raised by `render_sandbox`) are not in R019.6 and R019.5 Refuses. Their Triggers are the transition and `bind_plan`, which do not reach those codes. Closed by: decided D-7
- R-8: The R019.9 and R602.6 code is absent, so their codes (`SCENARIO_INVALID`, `SCENARIO_ROLE_ABSENT`) cannot be grepped. Closed by: decided D-4
- R-9: The author claims about R017.16 (no `verify` step), R018.6 (`https://` refused), R604.4 (preview in check, `INVENTORY_STALE`, `ROUTING_RULE_BROKEN` on new violations only) and R018.3 (guard busy raised in the in-guard re-probe) were re-read against the code and hold. Closed by: ARBORA-DEPLOY-R018.6

## Decisions addendum

- D-7: A `Refuses:` clause lists only codes reachable from the row's own Trigger. The sandbox duplicate-state and principal-loopback codes belong to the `up` and render paths and are carried by the sandbox rows that own them.
