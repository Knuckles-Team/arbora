# One-click provisioning from a host inventory

Seam between `ARBORA` and the repositories named below. The medulla side of the seam is `machine/contracts/one-click-provision.md` in the medulla repository; this file is the arbora side and holds no second definition of the engine behaviour.

Provider: medulla MEDULLA-MACHINE-R012
Provider: medulla MEDULLA-PLACEMENT-R700.3
Provider: medulla MEDULLA-MACHINE-R012.1
Provider: medulla MEDULLA-MACHINE-R012.2
Provider: medulla MEDULLA-MACHINE-R006.1
Provider: medulla MEDULLA-PLACEMENT-R700.7
Provider: medulla MEDULLA-PLACEMENT-R700.8
Provider: repository-manager RM-GOVERNANCE-R038
Provider: repository-manager RM-GOVERNANCE-R039
Provider: connector CONN-CONTAINER-MANAGER-MCP-R028
Provider: connector CONN-SYSTEMS-MANAGER-CONNECTOR-CONTENT-R010
Consumer: arbora ARBORA-DEPLOY-R605
Consumer: arbora ARBORA-DEPLOY-R605.1
Consumer: arbora ARBORA-DEPLOY-R605.2
Consumer: arbora ARBORA-DEPLOY-R605.4
Consumer: arbora ARBORA-DEPLOY-R605.5
Consumer: arbora ARBORA-DEPLOY-R605.6
Consumer: arbora ARBORA-DEPLOY-R605.7
Consumer: arbora ARBORA-DEPLOY-R605.8
Consumer: arbora ARBORA-DEPLOY-R605.9

## Wire shape

- `ARBORA-DEPLOY-R605.1`: `provision.plan` params `{inventory: {hosts_file: str} | {from_graph: true}, environment: "dev"|"prod", services: [ServiceRequest]}`; the engine returns the normalized hosts. Wire change: yes (new operation).
- `ARBORA-DEPLOY-R605.2`: `Decide` with `question_kind` `placement_plan` and the typed param `placement_plan {graph, body: {services, partition: {exclusive_engine, reserve}}}`. Wire change: no.
- `ARBORA-DEPLOY-R605.4`: governed fleet call to the repository-manager tool with the three request fields; the receipt has the three fields and no credential field. Wire change: no.
- `ARBORA-DEPLOY-R605.5`: governed fleet call `partition_report` with two stack targets; answer is the four lists. Wire change: no.
- `ARBORA-DEPLOY-R605.6`: governed fleet call `provision_preflight` with the host name; answer is the five fields. Wire change: no.
- `ARBORA-DEPLOY-R605.7`: operations `provision.plan` (verb ask, effect READ plus a stored plan under `Confirm.PLAN`) and `provision.apply` (verb act, effect WRITE, `Idempotency.KEY_REQUIRED`, `AuditClass.EVENT`). Wire change: yes (two operations).

## Refusal codes

- `HOSTS_FILE_INVALID`: the engine refused the hosts file; its `reason` (`bad_substrate` or `bad_environment` among others) and pointer are returned unchanged and the value is never echoed.
- `PARTITION_INFEASIBLE`: the engine abstained with `PartitionInfeasible` naming the rule; the plan is not stored.
- `PLACEMENT_INFEASIBLE`: the engine abstained because no host set satisfies the budgets; the plan is not stored.
- `DEV_ROOT_OUTSIDE_PARTITION`: repository-manager reports that the environment root lies outside the partition of the plan.
- `WORKSPACE_REMOVAL_UNPROVEN`: repository-manager reports that a workspace removal is not proven safe.
- `PARTITION_VIOLATION`: the report lists at least one shared port, network, volume or name between the two stacks.
- `PARTITION_REPORT_TARGET_UNKNOWN`: container-manager does not know one of the two stack targets.
- `PROVISION_PROBE_FAILED`: a probed value is below the plan need of the host, or a required runtime or the unit manager is absent.
- `PREFLIGHT_UNREACHABLE`: systems-manager cannot reach the host.
- `PROVISION_PLAN_STALE`: the hosts digest or the placement certificate recomputed at apply differs from the stored plan.

## Authoritative types

- `ARBORA-DEPLOY-R605.1`: `HostFacts` (frozen: `name: str`, `substrate: Literal["bare-metal","docker","k8s"] | None`, `environments: tuple[Literal["dev","prod"], ...]`, `cpu_millis: int`, `memory_bytes: int`, `storage_bytes: int`); `load_hosts(context, source, environment) -> tuple[HostFacts, ...]`.
- `ARBORA-DEPLOY-R605.2`: `ServiceRequest` (`name: str`, `environment: Literal["dev","prod","shared"]`, `is_engine: bool`, `cpu_millis: int`, `memory_bytes: int`, `storage_bytes: int`); `PlacementAnswer` (`plan: dict`, `certificate: str`, `why_not: dict[str, str]`, `abstained: str | None`); `ask_placement(context, hosts, services) -> PlacementAnswer`.
- `ARBORA-DEPLOY-R605.4`: `RepositoryStepRequest` (`manifest_ref: str`, `environment_root: str`, `selector: list[str]`); `WorkspaceReceipt` (`root: str`, `repositories: list[str]`, `worktree_root: str`); `repository_step(context, request) -> WorkspaceReceipt`.
- `ARBORA-DEPLOY-R605.5`: `PartitionReport` (`ports: list[int]`, `networks: list[str]`, `volumes: list[str]`, `names: list[str]`); `partition_step(context, stack_a, stack_b) -> PartitionReport`.
- `ARBORA-DEPLOY-R605.6`: `Preflight` (`cores: int`, `memory_bytes: int`, `free_bytes: dict[str, int]`, `runtimes: list[str]`, `unit_manager: str`); `preflight_step(context, host, need) -> Preflight`.
- `ARBORA-DEPLOY-R605.7`: `ProvisionPlan` (frozen: `plan_digest: str`, `hosts_digest: str`, `certificate: str`, `steps: tuple[Step, ...]`); `Step` (`id: str`, `kind: Literal["preflight","repository","partition","service"]`, `host: str`); `ProvisionRun` (`plan_digest`, `state` of the machine of `ARBORA-DEPLOY-R605.3`, `kind: Literal["provision","teardown"]`, `done: tuple[str, ...]`, `failed_step: str | None`, `receipts: dict[str, str]`).
- `ARBORA-DEPLOY-R605.8`: `ProbeResult` (frozen: `probe: str`, `host: str`, `verdict: Literal["pass","fail","skipped"]`, `reason: str | None`); `run_probes(context, run) -> tuple[ProbeResult, ...]`.

## Test vectors

- `tests/api/test_provision_served.py::test_the_plan_reads_the_hosts_file_and_drops_a_host_that_excludes_the_environment`.
- `tests/api/test_provision_served.py::test_one_machine_and_three_host_fixtures_give_a_plan_and_a_host_that_excludes_dev_abstains`.
- `tests/api/test_provision_served.py::test_the_repository_step_sends_manifest_root_and_selector_and_stores_only_the_receipt`.
- `tests/api/test_provision_served.py::test_a_shared_port_between_the_two_stacks_refuses_partition_violation`.
- `tests/api/test_provision_served.py::test_a_probe_below_the_need_refuses_provision_probe_failed_naming_the_field`.
- `tests/api/test_provision_served.py::test_apply_runs_the_steps_in_order_stops_at_the_first_failure_and_refuses_a_stale_plan`.
- The provider tests named in the medulla contract are the shared vectors; each side proves its calls against the same requests and refusal codes.
