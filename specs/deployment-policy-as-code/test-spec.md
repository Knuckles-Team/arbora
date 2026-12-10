# ARBORA-DEPLOY-POLICY test-spec

## Positive

- The manifest lint accepts a well-formed `deploy.yaml`. It accepts digest-pinned components.
  `plan` returns the typed diff against the live state. It mutates nothing.
  *(ARBORA-DEPLOY-POLICY-R001)*
- `apply` converges a fresh state to the manifest. It re-runs idempotently with an identical
  digest-bound receipt. *(ARBORA-DEPLOY-POLICY-R002)*
- Drift inspection reports a live change (replica count). It stays read-only.
  *(ARBORA-DEPLOY-POLICY-R003)*
- A compiled policy bundle enforces its scoped rules on a served mutation. Enforcement runs
  through the one access boundary. The same decision reaches the MCP and REST paths.
  *(ARBORA-DEPLOY-POLICY-R004)*
- `llms.txt` and the MCP best-practice resources match the deployed digest. The skill export
  carries the release digest stamp. *(ARBORA-DEPLOY-POLICY-R006)*

## Negative

- An unknown manifest key fails the lint. A duplicate key fails the lint. A floating
  (non-digest) image reference fails the lint.
- A destructive `apply` without an approval receipt refuses. A stale or expired receipt refuses.
  Only a fresh receipt admits the operation.
- A missing apply input names the gap and fails closed. Nothing fabricates. Nothing creates.
- Binding a second bundle to the same scope refuses. A grant under the proposed (not yet
  applied) policy refuses.
- Agent-surface generation on a stale reconciliation receipt refuses. A missing receipt
  refuses. The last-known-good surface stays served.

## Integration

- Full deployment loop: lint, plan, apply, introduce drift, surface the drift in plan, converge
  the drift through an approved destructive change.
- Policy loop: compile a bundle, bind it to a tenant scope, admit a mutation under it, revise
  the bundle, re-authorize grants only under the newly applied policy.
- Served loop: deploy a version, generate the agent surface, bump the deployed digest,
  regenerate the surface or fail closed.

## Quality and release proof

- Pytest, mypy, ruff, vulture, and the dependency-order gate pass.
- The policy compiler passes the no-duplicate-authority check against the existing RBAC
  evaluator.
- Release proof follows the repo release workflow. Exact-head receipts record in this
  directory.

## Test bindings

- `# spec: ARBORA-DEPLOY-POLICY-R001` — `tests/deployment/test_manifest.py` and `tests/api/test_deploy_manifest_served.py`
- `# spec: ARBORA-DEPLOY-POLICY-R002` — `tests/api/test_deploy_manifest_served.py`
- `# spec: ARBORA-DEPLOY-POLICY-R003` — `tests/api/test_deploy_manifest_served.py`
- `# spec: ARBORA-DEPLOY-POLICY-R004` — `tests/api/test_policy_bundle_served.py`
- `# spec: ARBORA-DEPLOY-POLICY-R006` — `tests/fleet/test_agent_surface_served.py`
- `# spec: ARBORA-DEPLOY-POLICY-R007` — `tests/api/test_deploy_manifest_served.py`

R005 is retired; its engine row has no caller.

## Row coverage

| Row | Test |
|---|---|
| `ARBORA-DEPLOY-POLICY-R001` | `tests/api/test_deploy_manifest_served.py::test_plan_returns_typed_diff_and_makes_no_write_call` and `tests/deployment/test_manifest.py::test_unknown_key_duplicate_key_and_floating_image_are_rejected` |
| `ARBORA-DEPLOY-POLICY-R002` | `tests/api/test_deploy_manifest_served.py::test_second_apply_makes_zero_calls_and_returns_identical_receipt` and `::test_missing_input_names_the_gap_and_creates_nothing` |
| `ARBORA-DEPLOY-POLICY-R003` | `tests/api/test_deploy_manifest_served.py::test_manual_replica_change_is_reported_as_drift` and `::test_destructive_apply_needs_a_fresh_approval_and_a_stale_one_expires` |
| `ARBORA-DEPLOY-POLICY-R004` | `tests/api/test_policy_bundle_served.py::test_bundle_ops_send_the_file_unchanged_and_decide_the_same_on_http_and_mcp`, `::test_scope_exclusivity_and_self_authorization_refusals_pass_through` and `::test_engine_without_the_policy_family_refuses_unavailable_naming_it` |
| `ARBORA-DEPLOY-POLICY-R006` | `tests/fleet/test_agent_surface_served.py::test_llms_txt_and_resources_match_the_deployed_digest` and `::test_stale_or_missing_receipt_refuses_generation` |
| `ARBORA-DEPLOY-POLICY-R007` | `tests/api/test_deploy_manifest_served.py::test_rollout_records_one_deployment_and_none_on_failure` |

## Failure modes

| Row | Invalid input | Missing dependency | Concurrency or race | Partial failure | Retry and idempotency | Timeout or limit | Authz boundary | Upgrade, migration, rollback |
|---|---|---|---|---|---|---|---|---|
| `ARBORA-DEPLOY-POLICY-R001` | ARBORA-DEPLOY-POLICY-R001 (unknown keys, a bad name or a floating image refuse). | ARBORA-DEPLOY-POLICY-R001 (an unnamed or failed live-state tool refuses LIVE_STATE_UNAVAILABLE). | n/a: the plan reads the manifest and live state once and writes nothing. | n/a: the plan writes nothing. | n/a: a plan is a read, so a repeat is safe. | n/a: the live-state read inherits the served fleet call bounds. | ARBORA-DEPLOY-POLICY-R001 (a live-state tool that needs confirmation refuses LIVE_STATE_TOOL_NOT_READ). | ARBORA-DEPLOY-POLICY-R001 (the strict loader refuses unknown keys of another schema version). |
| `ARBORA-DEPLOY-POLICY-R002` | ARBORA-DEPLOY-POLICY-R001 (an invalid manifest refuses before any call). | ARBORA-DEPLOY-POLICY-R002 (a missing input refuses before any call). | ARBORA-DEPLOY-POLICY-R002 (a changed diff refuses PLAN_MISMATCH against the confirmed digest). | ARBORA-DEPLOY-POLICY-R002 (a failed step stops the apply with ROLLOUT_FAILED). | ARBORA-DEPLOY-POLICY-R002 (a converged re-run makes zero effect calls and returns the same receipt). | n/a: each step inherits the served fleet call bounds. | ARBORA-DEPLOY-POLICY-R003 (a destructive change needs an approved elevation). | ARBORA-DEPLOY-POLICY-R002 (keys carry the manifest digest, so a new manifest never replays old effects). |
| `ARBORA-DEPLOY-POLICY-R003` | ARBORA-DEPLOY-POLICY-R003 (a justification of another digest refuses APPROVAL_MISMATCH). | ARBORA-DEPLOY-POLICY-R003 (no bound elevation service refuses). | ARBORA-DEPLOY-POLICY-R002 (the fresh diff must match the confirmed plan digest). | n/a: the approval check runs before any effect call. | n/a: the check reads the elevation and changes nothing. | ARBORA-DEPLOY-POLICY-R003 (an elapsed elevation refuses APPROVAL_EXPIRED). | ARBORA-DEPLOY-POLICY-R003 (the approver differs from the requester). | n/a: the row adds no stored shape and reuses the elevation record. |
| `ARBORA-DEPLOY-POLICY-R004` | ARBORA-DEPLOY-POLICY-R004 (a bad name or bundle refuses POLICY_BUNDLE_INVALID). | ARBORA-DEPLOY-POLICY-R004 (an engine without the policy family refuses and names it). | n/a: arbora holds no rule state and the engine owns the bind. | n/a: arbora sends one engine call and writes nothing itself. | ARBORA-DEPLOY-POLICY-R004 (bind goes to the engine as an idempotent call). | n/a: the row sends one engine call and adds no wait. | ARBORA-DEPLOY-POLICY-R004 (bind needs the fleet control scope and console confirmation). | ARBORA-DEPLOY-POLICY-R004 (both operations refuse until the pinned engine declares the policy model). |
| `ARBORA-DEPLOY-POLICY-R006` | ARBORA-DEPLOY-POLICY-R006 (an unknown best-practice topic refuses). | ARBORA-DEPLOY-POLICY-R006 (a missing receipt refuses with the unreconciled status). | n/a: each request builds its artifact from the immutable registry. | ARBORA-DEPLOY-POLICY-R006 (a refused gate publishes nothing). | n/a: a read of the artifact is safe to repeat. | ARBORA-DEPLOY-POLICY-R006 (a receipt older than the maximum age refuses as stale). | n/a: the surface lists operation names only and each operation keeps its own admission. | ARBORA-DEPLOY-POLICY-R006 (each artifact names its release digest). |
| `ARBORA-DEPLOY-POLICY-R007` | n/a: the record carries values the apply already validated. | ARBORA-DEPLOY-POLICY-R007 (a refused record marks the component unrecorded). | n/a: the apply records components one at a time. | ARBORA-DEPLOY-POLICY-R007 (a failed record refuses and names the unrecorded components). | ARBORA-DEPLOY-POLICY-R007 (each record carries a key from the manifest digest and the component). | n/a: the record inherits the served invoke step bounds. | ARBORA-DEPLOY-POLICY-R002 (the record runs as the apply caller through the same invoke step). | n/a: the row adds no stored shape of its own. |
