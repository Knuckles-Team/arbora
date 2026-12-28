# ARBORA-RELEASE — Test specification

Governing [spec](spec.md). Evidence remains PENDING.

| Test ID | Requirement | Level | Fixture and input | Expected observation |
|---|---|---|---|---|
| T-RL-01 | RL-01 | Contract | Signed candidate with full revisions and `sha256` artifacts | Canonical manifest digest and reviewable dry-run graph. |
| T-RL-02 | RL-01 | Negative | Mutable tag, malformed digest, bad signature, duplicate component | Refusal before apply with stable error code and no target mutation. |
| T-RL-03 | RL-02 | Unit | Engine → Arbora → WebUI and optional connector edges | Stable topological order; disabled optional component excluded. |
| T-RL-04 | RL-02 | Negative | Missing required predecessor or cycle | Refusal identifies offending edge; no partial rollout. |
| T-RL-05 | RL-03 | Integration | Disposable target with matching predecessor digests and probes. | Each dependent starts only after predecessor readiness and function pass. |
| T-RL-06 | RL-03 | Negative | Stale image, incompatible API, failing function or timeout | Dependent not started; exact stage failure receipt. |
| T-RL-07 | RL-04 | Served | Installed wheel, engine binary, local identity fixture, MCP/REST | Local canary and separate authenticated/denied served receipts tied to candidate. |
| T-RL-08 | RL-05 | Fault injection | Later stage fails after prior stage passes | Scheduling stops. Reversible previous digest restored and reprobed, or recovery pending. |
| T-RL-09 | RL-06 | CI and release | Clean checkout fixture and hosted release job | PR job needs no private service. Release job attaches digest, integration and consumer evidence. |
| T-RL-10 | RL-07 | Contract | Candidate with fixture secret references and tokens. | Receipt has digests, stage order, time and public evidence URL. It has no credential or private endpoint. |
| T-RL-11 | ARBORA-RELEASE-R003.9 | Served | Two-connector fleet fixture: one healthy connector and one stale pack | One PASS and one FAIL with cause `(d) pack stale`. The promotion step refuses. |
| T-RL-13 | ARBORA-RELEASE-R003.4.5 | Served | A permitted tool, an unscoped tool and a replayed record | The pipeline runs under caller authority. Refusal is typed. The replay repeats no effect. Each call has one audit event. |
| T-RL-14 | ARBORA-RELEASE-R003.4.8 | Served | Four step outcomes and a secret argument | Each step lists arguments, result, outcome, key and audit reference. The secret is masked. |
| T-RL-15 | ARBORA-RELEASE-R003.4.9 | Integration | `process.run` through the harness | The governed caller is bound to the invoke pipeline. No direct gateway call happens. |
| T-RL-17 | ARBORA-RELEASE-R003.4.12 | Served (planned) | `tests/api/test_child_message_served.py::test_retry_delivers_at_most_once`: active child, duplicate key, conflicting content, stale revision | One safe-boundary delivery, one receipt, no new root run. |
| T-RL-18 | ARBORA-RELEASE-R003.4.13 | Served (planned) | `tests/api/test_child_continuation_served.py::test_retry_starts_one_continuation`: completed child, repeated tuple, changed history | One new run, same receipt on replay, conflict on changed history. |
| T-RL-19 | ARBORA-RELEASE-R003.2 | Integration (planned) | `tests/release/test_exit_ingestion_receipts.py::test_sync_receipt_reads_back_through_ask` and `tests/deployment/test_exit_criteria.py::test_shipped_matrix_has_seven_rows_that_resolve_to_collected_tests` | Sync receipt reads back; each of the seven matrix rows resolves to a collected test. |
| T-RL-20 | ARBORA-RELEASE-R003.3 | Served (planned) | `tests/release/test_exit_query_proofs.py::test_uql_and_nl_questions_answer_from_ingested_facts` over HTTP and MCP | Answers carry provenance; an unsupported question returns the engine abstention unchanged. |
| T-RL-21 | ARBORA-RELEASE-R003.5 | Served (planned) | `tests/release/test_exit_connector_certification.py::test_certified_connector_onboards_and_the_engine_holds_its_pack` | A certified fixture connector onboards and `fleet.packs.status` shows its pack; an uncertified one is refused. |
| T-RL-22 | ARBORA-RELEASE-R003.6 | Served (planned) | `tests/release/test_exit_write_back_receipt.py::test_confirmed_commit_returns_the_engine_journal_receipt` | Preview, confirm and commit give one journal receipt; a repeated key runs no second effect. |
| T-RL-23 | ARBORA-RELEASE-R003.7 | Served (planned) | `tests/release/test_exit_login_probe.py::test_browser_login_through_the_issuer_reaches_a_verified_session` with the loopback issuer | Login reaches a verified session. |
| T-RL-24 | ARBORA-RELEASE-R003.8 | Served (planned) | `tests/release/test_exit_typed_abstention.py::test_capability_question_with_no_agent_returns_typed_abstention` | The reply carries `uncovered_capability` unchanged. |
| T-RL-25 | ARBORA-RELEASE-R003.10 | Integration (planned) | `tests/deployment/test_exit_criteria_served.py::test_release_plan_refuses_unmet_obligation` through the real CLI with a junit file | Exit 1 with `EXIT_CRITERIA_UNMET` and the missing obligation id; skipped tests count as missing. |
| T-RL-40 | ARBORA-RELEASE-R003.11 | L2 | `tests/test_real_boot_connectors.py::test_every_connector_stays_served_through_every_restart`, `tests/deployment/test_release_workflow_sources.py::test_nothing_is_published_before_the_connectors_survive_their_restarts` | Every connector is served and one real read succeeds after each step. A missing connector, a refused read or a skip stops the publish. |

## Verification record

For each command and served probe, record exact source commit, candidate manifest digest, artifact digest, environment class, timestamp, CI URL and pass/fail. Run focused manifest/order/rollback tests, full applicable Python checks, cccc/KISS/Dupehound/jscpd gates, build/wheel smoke, and release-only hosted probes. A missing fixture or unavailable hosted environment leaves acceptance open; it does not create a pass.

`ARBORA-RELEASE-R003.4.4`: Start-up publishes every served tenant under the process authority. A request for an unpublished tenant refuses `UNAVAILABLE` and publishes nothing. A caller whose scopes differ from the process reads the published pin.

The pin serialization regression uses the released engine codec on the actual
export after generation, file serialization and parsing. Its digest must stay
unchanged, and outer metadata ordering must be deterministic. Startup rejects
body corruption or reordering even when the declared digest matches the engine.
The startup publisher sends the roundtripped body through the public generated
AgentComponent adapter and retains only the returned definition digest. The
contract test records the transport. It does not prove durable native storage.

The receipt follow-up uses the real Arbora action-policy owner with a recorded
audit backend. A new schema request binds its component, version, digest,
tenant, graph, actor and policy revision. A wrong action or digest, a changed
session, missing scope or failed audit must cause zero publication calls.
Default policy must hold the action. A matching current component reuses its
engine definition without a new write receipt. These are bounded adapter
tests, not native admission, approval-grant or durable run acceptance.
Force an audit ID collision and a write exception separately. Both must yield
no effect-authorizing receipt and zero schema publication calls.
Substituting an older same-intent receipt must also fail, including when a
fresh decision holds or denies the request. Check the audit ID and disposition.

## Child interaction acceptance (pending)

- `ARBORA-RELEASE-R003.4.12`: exercise the served invoke path with exact child targeting, duplicate keys, conflicting content, stale lifecycle, completion/cancellation race and queued-versus-applied receipts. Observe one safe-boundary delivery, no new root, no authority widening and no budget reset.
- `ARBORA-RELEASE-R003.4.13`: continue a completed grandchild through installed owner history and AU; assert one new run, explicit predecessor, correct child-only history, fresh turn counters and enclosing ceilings. A fake context ID, foreign child, failed/cancelled state, unsupported checkpoint or mismatched history revision produces no model/tool effect.

## Row coverage

| Row | Test |
|---|---|
| `ARBORA-RELEASE-R001.4` | `tests/deployment/test_ci_workflow.py::test_hooks_and_tests_run_as_serialized_jobs_and_the_hook_cache_is_pruned` |
| `ARBORA-RELEASE-R001.5` | `tests/test_heavy_engine_grouping.py::test_a_module_with_its_own_boot_or_the_shared_stack_is_marked_heavy`; `tests/observability/test_boot_phases.py::test_a_phase_logs_its_time_even_when_it_raises` |
| `ARBORA-RELEASE-R001.6` | `tests/release/test_reproducible_release_build.py::test_the_release_build_exports_the_commit_and_calls_the_shared_step` |
| `ARBORA-RELEASE-R003.4.3` | `tests/architecture/test_dependency_manifest_pins_published_packages.py::test_manifest_declares_each_split_repository_package` and `tests/api/test_task_plans.py::test_an_engine_without_task_plans_is_refused_by_name` |
| `ARBORA-RELEASE-R003.4.18` | `tests/api/test_invoke_contract.py::test_a_recorded_success_carries_the_audit_ref_of_its_own_call` |

## Failure modes

| Row | Invalid input | Missing dependency | Concurrency or race | Partial failure | Retry and idempotency | Timeout or limit | Authz boundary | Upgrade, migration, rollback |
|---|---|---|---|---|---|---|---|---|
| `ARBORA-RELEASE-R003.4.1` | ARBORA-RELEASE-R003.4.1 (a plan with a step that needs an unknown step is refused) | ARBORA-RELEASE-R003.4.1 (without an engine no plan runs) | ARBORA-RELEASE-R003.4.1 (never more steps at once than the plan allows) | ARBORA-RELEASE-R003.4.1 (a failed step starts no step that needs it) | n/a: a new request asks for a new plan | ARBORA-RELEASE-R003.4.1 (the limits of the plan hold) | ARBORA-RELEASE-R003.4.1 (a receipt for another principal is refused) | n/a: the row stores nothing |
| `ARBORA-RELEASE-R003.4.5` | ARBORA-RELEASE-R003.4.5 (a tool that the plan does not name is refused) | ARBORA-RELEASE-R003.4.5 (without a connector the step fails) | n/a: each step has its own key | ARBORA-RELEASE-R003.4.5 (a refused step runs nothing) | ARBORA-RELEASE-R003.4.5 (the replay of a record repeats no effect) | n/a: the limit of the called operation holds | ARBORA-RELEASE-R003.4.5 (the step has the rights of the caller, without the right to approve) | n/a: the row stores nothing |
| `ARBORA-RELEASE-R003.4.8` | ARBORA-RELEASE-R003.4.8 (a reference that did not resolve is named) | n/a: the reply comes from the run itself | n/a: the steps stand in the order of the plan | ARBORA-RELEASE-R003.4.8 (a failed step is told with its outcome) | n/a: a read repeats nothing | n/a: the limits of the step result hold | ARBORA-RELEASE-R003.4.8 (a secret in an argument or a result is masked) | n/a: the row stores nothing |
| `ARBORA-RELEASE-R001.4` | ARBORA-RELEASE-R001.4 (the bound workflow test fails when the checks.yml `gates` job stops running on `ubuntu-latest` or the full-suite step disappears) | ARBORA-RELEASE-R001.2 (the published base is set only from a real previous push, so a run with no previous push sets no base) | ARBORA-RELEASE-R001.4 (`tests` needs `gates`, so the two serialized jobs never run at once and neither carries the other's time) | ARBORA-RELEASE-R001.4 (a red gate fails the run and the tag `build` never starts, so nothing is published) | ARBORA-RELEASE-R001.4 (a re-run restores its own pruned cache and runs the same gates over the same files) | ARBORA-RELEASE-R001.4 (each serialized job keeps its own timeout cap) | n/a: the jobs run repository checks with the workflow token and hold no engine authority | n/a: no state migrates, so a rollback reverts the workflow file |
| `ARBORA-RELEASE-R003.4.3` | ARBORA-RELEASE-R003.4.3 (a path or git source for meristem, scion-sdk or medulla fails the manifest test) | ARBORA-RELEASE-R003.4.3 (an engine without `TaskPlan` makes a plan refuse `UNAVAILABLE`) | n/a: resolving the manifest holds no shared state | n/a: an install either resolves every floor or fails before arbora starts | ARBORA-RELEASE-R003.4.3 (re-resolving the same manifest installs the same releases) | n/a: resolution carries no timeout of its own | n/a: the manifest names public packages and holds no authority | ARBORA-RELEASE-R003.4.3 (a rollback restores the previous pins in the manifest and lock) |
| `ARBORA-RELEASE-R001.5` | ARBORA-RELEASE-R001.5 (a module that boots a stack without the marker fails the grouping test) | ARBORA-RELEASE-R001.4 (the serialized jobs) | ARBORA-RELEASE-R001.5 (one engine at a time, never under xdist) | ARBORA-RELEASE-R001.5 (a failed phase still logs its time) | n/a: a rerun repeats the same two steps | ARBORA-RELEASE-R001.5 (the readiness bound stays 180 s) | n/a: the steps run repository tests with the workflow token and hold no engine authority | n/a: no state migrates |
| `ARBORA-RELEASE-R001.6` | n/a: the commit is named by the maintainer | n/a: a missing build tool fails the build command and nothing is copied out | n/a: each build runs in its own copy | n/a: files are copied out only after both builds match | n/a: a rebuild repeats identically | n/a: local build | n/a: no principal is served | n/a: no stored state |
| `ARBORA-RELEASE-R003.11` | ARBORA-RELEASE-R003.11 (an old manifest withdraws no connector) | ARBORA-RELEASE-R003.11 (a connector that cannot be installed fails the gate) | n/a: the steps run one after another | ARBORA-RELEASE-R003.11 (one missing connector fails the step) | ARBORA-RELEASE-R003.11 (a restart at once writes no record twice) | ARBORA-RELEASE-R003.11 (each step waits a bounded time) | ARBORA-RELEASE-R003.11 (each import and the external server need a named admission) | ARBORA-RELEASE-R003.11 (a start after SIGKILL recovers the stored state) |

## Row test entries

- `ARBORA-RELEASE-R003.4.1`: `tests/api/test_task_plans.py::test_a_result_goes_as_data_into_the_call_of_another_connector` observes that only the checked plan of the engine runs, step after step.
