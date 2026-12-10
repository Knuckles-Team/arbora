# ARBORA-DEPLOY-POLICY — Research

Governing plan: [plan.md](plan.md). Phase 0 lists no open unknowns. This file holds the readiness record.

## Grounding

- Operations: `arbora/api/ops/deploy.py:634` (`operations`) declares `deploy.manifest.plan` (read) and `deploy.manifest.apply` (destructive, plan confirmation).
- Plan handler: `arbora/api/ops/deploy.py:513` (`handle_manifest_plan`); live state is read at `arbora/api/ops/deploy.py:475` (`_read_live`).
- Apply handler: `arbora/api/ops/deploy.py:558` (`handle_manifest_apply`); approval is checked at `arbora/api/ops/deploy.py:531`.
- Domain: `arbora/api/domain/deployment/manifest.py:131` (`load_manifest`), `:228` (`plan_manifest`), `:273` (`apply_manifest`) and `:313` (`record_rollout`).
- Strict loader: `arbora/api/domain/deployment/image_digests.py:65` (`StrictLoader`) and `:89` (`load_strict`).
- Policy bundles: `arbora/api/ops/policy.py:109` and `:116` call `_send_bundle`; the loader is `arbora/api/domain/deployment/policy_bundle.py:72`.
- Pin-lag guard: `arbora/pin_lag/medulla.py` provides `require_models`, which `arbora/api/ops/policy.py:93` calls.
- Agent surface: `arbora/fleet/agent_surface.py:80` (`build_llms_txt`), registered by `arbora/mcp_server/runtime.py:864`; the route entry is `arbora/api/http/protocol_routes.py:34`.
- Skill export: `arbora/fleet/agent_surface_cli.py:20` declares `--digest-stamp`.
- Publication gate: `arbora/api/domain/fleet/mcp_resource_reconciliation.py:75` (`gate_mcp_resource_publication`).
- Invoke step binding: `arbora/mcp_server/served_invocation.py:839` binds `plan_step_invoke`.
- Store: none of its own; `ApplyReceipt` (`arbora/api/domain/deployment/manifest.py:100`) is a value, and the engine keeps the effect journal and the deployment record.
- Existing rows: `ARBORA-DEPLOY-R017.18`, `ARBORA-DEPLOY-R017.21`, `ARBORA-OPS-R853.1`, `ARBORA-MCP-RESOURCES-R001`, `ARBORA-IDENTITY-R001`.
- Cross-repo rows: `MEDULLA-IDENTITY-R702` owns the engine policy family; `MEDULLA-IDENTITY-R703` is retired with `ARBORA-DEPLOY-POLICY-R005`.

## Assumptions

- A-1: The live state comes from one named read tool. Status: resolved-by-fact `arbora/api/ops/deploy.py:459`. Decision: `deploy.yaml` names it under `tools.live_state.<target>`.
- A-2: The surface has no receipt until the engine serves one. Status: resolved-by-fact `arbora/fleet/agent_surface.py:140`. Decision: the served route answers the unreconciled refusal until then.
- A-3: Single-word or hyphenated refusals cannot fill a Refuses clause. Status: decided D-1. Decision: `UNAVAILABLE` and `reingestion-unreconciled` stay in the row prose.
- A-4: The approval reads a bound elevation service. Status: decided D-2. Decision: the row names the real seam, and the binding gap goes to the owner.
- A-5: Apply converges create, update and scale entries only. Status: decided D-3. Decision: a destroy entry needs approval, but apply runs no removal step.

## Gap sweep

- crud: ARBORA-DEPLOY-POLICY-R002
- consumers: ARBORA-DEPLOY-POLICY-R006
- config: ARBORA-DEPLOY-POLICY-R001
- docs: ARBORA-DEPLOY-POLICY-R006
- observability: ARBORA-DEPLOY-POLICY-R007
- security-privacy: ARBORA-DEPLOY-POLICY-R003
- performance: n/a: plan and apply run once per operator action and hold no hot path
- deploy: ARBORA-DEPLOY-POLICY-R002
- non-goals: n/a: arbora holds no policy evaluator, since the engine retired its predicate row

## Contradictions

- same-repo: C-1, C-2, C-3
- cross-repo-index: none found; `MEDULLA-IDENTITY-R702` provides the policy family that `ARBORA-DEPLOY-POLICY-R004` sends to
- constitution: none found; arbora keeps no rule table and fabricates no receipt
- ecosystem-boundaries: none found; arbora serves the operations and the engine enforces policy
- C-1: The rows cited `arbora/deployment/` modules, but the code lives under `arbora/api/domain/deployment/`. Resolution: resolved ARBORA-DEPLOY-POLICY-R001.
- C-2: `ARBORA-DEPLOY-POLICY-R003` named an access service file that does not exist. No host composition binds `elevation_service`, so outside tests a destructive apply refuses. Resolution: decided D-2.
- C-3: `ARBORA-DEPLOY-POLICY-R003` approves a destroy, but `apply_manifest` skips destroy entries (`arbora/api/domain/deployment/manifest.py:288`). Resolution: decided D-3.

## Decisions

- D-1: A Refuses clause names only upper-snake codes with an underscore. `UNAVAILABLE` and the gate status `reingestion-unreconciled` stay in the row prose.
- D-2: `ARBORA-DEPLOY-POLICY-R003` names `_require_destructive_approval` and `ElevationService.list_elevations`. The missing production binding of `elevation_service` is a code defect for the owner. `arbora/api/ops/access_service.py:53` builds an `ElevationService` per call, but nothing places it in `context.services`.
- D-3: Apply converges only create, update and scale entries, as `ARBORA-DEPLOY-POLICY-R002` states. A destroy entry stays reported and approved, and apply removes nothing. This is a code defect for the owner: the approval is consumed, the component stays live and a rerun repeats the same destroy entry.

## Alternatives

- A rule evaluator in arbora. Rejected: the engine compiles and enforces policy in its one access boundary.
- A second approval store for destructive changes. Rejected: the elevation service already holds the two-person rule.
- A timestamp in the apply receipt. Rejected: a converged re-run must return the same receipt.

## Review

- Author: spec-readiness author agent ARB-B
- Reviewer: spec-readiness reviewer agent ARB-B-REV
- R-1: R002 said apply_manifest checks the plan digest, but handle_manifest_apply does (deploy.py:571), and it also raises R001 and approval codes. Closed by: ARBORA-DEPLOY-POLICY-R002 | decided D-1
- R-2: R003 omitted the UNAVAILABLE refusal of an unbound elevation_service (deploy.py:537) and that destroy entries run nothing (manifest.py:288). Both are code defects, now stated plainly. Closed by: ARBORA-DEPLOY-POLICY-R003 | decided D-2
- R-3: R006 hid that deployed_surface binds no_receipt (agent_surface.py:140), so every artifact refuses today. Closed by: ARBORA-DEPLOY-POLICY-R006 | decided D-1
- R-4: Checked R001, R004, R007 cites and codes: deploy.py:475, :513, :531, :558, manifest.py:228, :273, :313, policy.py:109, :116, policy_bundle.py POLICY_BUNDLE_INVALID, engine_errors.py:295. All real. Closed by: ARBORA-DEPLOY-POLICY-R001 | decided D-1
