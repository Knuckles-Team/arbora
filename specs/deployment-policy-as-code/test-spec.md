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
| `ARBORA-DEPLOY-POLICY-R004` | `tests/api/test_policy_bundle_served.py::test_bundle_ops_send_the_file_unchanged_and_decide_the_same_on_http_and_mcp`, and `::test_scope_exclusivity_and_self_authorization_refusals_pass_through` |
| `ARBORA-DEPLOY-POLICY-R006` | `tests/fleet/test_agent_surface_served.py::test_llms_txt_and_resources_match_the_deployed_digest` and `::test_stale_or_missing_receipt_refuses_generation` |
| `ARBORA-DEPLOY-POLICY-R007` | `tests/api/test_deploy_manifest_served.py::test_rollout_records_one_deployment_and_none_on_failure` |

## Failure modes

| Row | Invalid input | Missing dependency | Concurrency or race | Partial failure | Retry and idempotency | Timeout or limit | Authz boundary | Upgrade, migration, rollback |
|---|---|---|---|---|---|---|---|---|
| `ARBORA-DEPLOY-POLICY-R004` | ARBORA-DEPLOY-POLICY-R004 (a file the strict loader rejects is refused before it is sent) | n/a: the engine policy family is a released dependency | n/a: the engine serializes binds | n/a: the engine binds a bundle whole or refuses it | n/a: a validate is a pure read | n/a: no deadline of its own | ARBORA-DEPLOY-POLICY-R004 (scope exclusivity and self-authorization refuse) | n/a: no migration |
| `ARBORA-DEPLOY-POLICY-R001` | ARBORA-DEPLOY-POLICY-R001 (an unknown or duplicate key is an error, and an image that is not a digest reference is refused as IMAGE_NOT_DIGEST_PINNED) | ARBORA-DEPLOY-POLICY-R001 (a live-state read that does not run refuses the plan with one of the two live-state codes) | n/a: the plan reads the live state and writes nothing, so two plans do not conflict | n/a: the plan is one read that returns a full diff or a refusal | n/a: a repeated plan reads the same manifest and writes nothing | ARBORA-DEPLOY-POLICY-R001 (the manifest name must match a fixed pattern of up to 64 characters) | ARBORA-DEPLOY-POLICY-R001 (the plan needs scope ops:read to run) | n/a: the plan is read-only and reads the manifest as it is, so no migration applies |
| `ARBORA-DEPLOY-POLICY-R002` | ARBORA-DEPLOY-POLICY-R002 (a confirmed plan digest that differs from the recomputed diff is not applied) | ARBORA-DEPLOY-POLICY-R002 (a missing input refuses MANIFEST_INPUT_MISSING and names the gap before any call) | ARBORA-DEPLOY-POLICY-R002 (each component's calls carry the key prefix of that component and the manifest digest) | ARBORA-DEPLOY-POLICY-R002 (each component reports its own outcome in the receipt) | ARBORA-DEPLOY-POLICY-R002 (a re-run on a converged state makes zero effect calls and returns the same receipt) | n/a: the receipt holds one entry per manifest component, so no paging applies | n/a: the apply adds no access rule beyond the op it is registered under | n/a: the row adds a new receipt and changes no existing stored record |
| `ARBORA-DEPLOY-POLICY-R003` | ARBORA-DEPLOY-POLICY-R003 (a justification that is not the deploy-destructive text with the destructive digest is refused as APPROVAL_MISMATCH) | ARBORA-DEPLOY-POLICY-R003 (a destructive apply with no approval elevation id is refused as APPROVAL_REQUIRED) | n/a: the approval is read once and the row keeps no shared approval state | n/a: the drift read writes nothing, so a refusal leaves no partial change | n/a: a repeated plan reads drift again and writes no approval state | ARBORA-DEPLOY-POLICY-R003 (an elevation with no remaining time is refused as APPROVAL_EXPIRED) | ARBORA-DEPLOY-POLICY-R003 (the approver differs from the requester, as the elevation rule requires) | n/a: the row adds no approval store and keeps the existing elevation service |
| `ARBORA-DEPLOY-POLICY-R006` | n/a: the page is one fixed document and takes no caller input | ARBORA-DEPLOY-POLICY-R006 (a stale or missing receipt publishes nothing and the gate result reads reingestion-unreconciled, without an error code) | n/a: the page is built from one receipt and changes no shared state | ARBORA-DEPLOY-POLICY-R006 (every artifact calls the gate first, so a refused gate publishes nothing; the code gives a reason in lower case and no taxonomy code) | n/a: the page is read-only, so a repeated request changes nothing | n/a: the page is one text document, so no page or size limit applies | n/a: the page lists served operations and adds no access rule of its own | ARBORA-DEPLOY-POLICY-R006 (the skill export stamps the release digest into each header) |
| `ARBORA-DEPLOY-POLICY-R007` | n/a: the record takes the artifact digest, target and time the rollout produced, with no caller input | ARBORA-DEPLOY-POLICY-R007 (a failed record sets the component outcome to unrecorded and is refused as unavailable) | n/a: each component records its own deployment, so records do not share one entry | ARBORA-DEPLOY-POLICY-R007 (a failed record marks only that component as unrecorded) | n/a: the record is one step per component and keeps no retry state | n/a: the record is one small call with the digest, target and time and no size part | ARBORA-DEPLOY-POLICY-R007 (the record goes through the same governed pipeline step as the apply steps) | n/a: the helper adds a call and no stored data changes shape |
