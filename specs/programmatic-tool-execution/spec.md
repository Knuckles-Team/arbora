# ARBORA-PTE — Programmatic tool execution

Owner: arbora (`ARBORA`). Sole owner of the composed execution operation, its admitted tool set, per-call governance, resource budgets, effect boundary and isolation boundary.

Component: Programmatic tool execution

Part: arbora.execution — Programmatic tool execution

Depends-on: none.

References: none.

## User Scenarios & Testing

### User Story 1 - Compose admitted tools in one call (Priority: P1)

As an agent operator, I submit program text that composes several of my admitted tools in one operation. The outcome is one composed result with per-call audit records instead of N separate door calls. The reason is that a multi-step task stays one governed run: one admission decision, one budget, one trace.

**Acceptance Scenarios**:

1. **Given** a caller whose admitted tool set contains two read tools, **When** the caller runs program text that calls both tools through the execution bridge, **Then** the operation returns the composed result, captured logs, one audit record per call and the run identifiers.
2. **Given** the same caller, **When** the program text completes within its budgets, **Then** the response carries the composed value, the captured logs, the per-call records, the run and trace identifiers and the registry digest of the generation that admitted the run.

### User Story 2 - Governance holds inside the program (Priority: P1)

As an operator, I need every tool call inside a composed program to carry the same governance as a direct call. The outcome is that composition cannot launder an unadmitted or unauthorized call. The reason is that the composed result must be as trustworthy as each direct call it contains.

**Acceptance Scenarios**:

1. **Given** a caller and an admitted tool whose authority can change mid-run, **When** the program calls that tool, **Then** the call rechecks item authority at call time through the fleet gateway, exactly as a direct `fleet.call` does.
2. **Given** a program that calls a destructive-effect item, **When** the call arrives at the bridge, **Then** the call refuses with a typed refusal naming the item, and no effect occurs.
3. **Given** a composed run, **When** its calls finish, **Then** the audit trail holds one privacy-safe record per call under the run's trace, and no record carries program text or argument values.

### User Story 3 - Bounded and isolated execution (Priority: P2)

As a platform owner, I need each run bounded in time, calls, output size and memory, and isolated from the host. The outcome is that adversarial program text compromises an empty sandbox, never arbora. The reason is that caller program text is untrusted input like any other served argument.

**Acceptance Scenarios**:

1. **Given** a run over its wall-clock budget, **When** the budget expires, **Then** the sandbox ends, every in-flight call settles and no process is left; a resource kill reports distinctly from a timeout.
2. **Given** program text running in the code step sandbox, **When** it attempts filesystem, network or credential access, **Then** the attempt fails; secrets reach tools only host-side at call time and never appear to program text.

### Edge Cases

- A requested tool name outside the admitted set refuses with the closed code `UNKNOWN_TOOL`; nothing is silently dropped and nothing is added.
- A tool call that never settles is settled when the run door closes, and the sandbox is disposed in `finally`.
- The authorization policy is unavailable at invoke time: the operation refuses and no degraded path runs.
- The harness code step or a sandbox layer is missing: the operation refuses with the typed code `UNAVAILABLE`.
- The registry generation changes between admission and a call: the call rechecks authority at call time and refuses on a mismatch.
- Program output exceeds the output cap: the host truncates at the cap and records the truncation.
- A run ends by memory kill: the exit classification reports the kill distinctly from a wall-clock timeout.
- A program attempts to register, load or unload a tool: no registration surface exists inside execution; the attempt fails as unknown program content.
- The same idempotency key is presented twice: the existing envelope mechanism answers the repeat as it does for every write operation.

## Requirements

- **FR-001**: One operation runs caller-supplied program text over exactly the caller's admitted tool set and returns the composed result with per-call audit records, captured logs and run identifiers. Rows: `ARBORA-PTE-R001`.
- **FR-002**: The admitted tool set is the only tool set: admission is computed at invoke time, a requested subset is intersected and never expands, and program text cannot widen the exposed set. Rows: `ARBORA-PTE-R002`.
- **FR-003**: Every in-program call rechecks item authority at call time through the fleet gateway and records one privacy-safe tool-call record under the run's trace. Rows: `ARBORA-PTE-R003`.
- **FR-004**: Every run carries a wall-clock timeout, a tool-call count cap, an output-size cap and a memory limit; expiry ends the sandbox, settles in-flight calls and leaves no process. Rows: `ARBORA-PTE-R004`.
- **FR-005**: A composed program performs no effect the caller could not perform directly: destructive items refuse inside programs and writes follow the direct-call rules. Rows: `ARBORA-PTE-R005`.
- **FR-006**: Program text runs in a dedicated unprivileged environment with no filesystem, network or credential access beyond host-bridged calls; secrets stay host-side. Rows: `ARBORA-PTE-R006`.
- **FR-008**: The host reports once, at startup, whether the code step can run, so a host without its sandbox says so in health output rather than failing each call. Rows: `ARBORA-PTE-R008`.
- **FR-009**: A running program can search the caller's tools through the same door without widening its run. Rows: `ARBORA-PTE-R009`.
- **FR-010**: An operator can compare one composed run with the same calls made one by one, for tokens and latency. Rows: `ARBORA-PTE-R010`.
- **FR-011**: The code-mode benchmark measures door round trips and wall time for one program calling several tools in one `execution.run` against sequential `fleet.call` for the same tools; the served `execution.run` request is the registered operation's own params model, validated at the door; a fan-out driver refuses the comparison. Rows: `ARBORA-PTE-R011`.

## Success Criteria

- **SC-001**: One composed run of two admitted read tools returns the composed value, logs, per-call records and run identifiers in one response. Rows: `ARBORA-PTE-R001`.
- **SC-002**: A requested tool outside the admitted set refuses every time with the closed code, and the tool never executes. Rows: `ARBORA-PTE-R002`.
- **SC-003**: Every in-program call yields exactly one audit record carrying digests, counts and timing; zero records carry program text or argument values. Rows: `ARBORA-PTE-R003`.
- **SC-004**: A run over its wall clock ends, settles every in-flight call and leaves no process; a memory end reports distinctly from a timeout. Rows: `ARBORA-PTE-R004`.
- **SC-005**: A destructive item called inside a program refuses by item name; a write item follows the direct-call rules and the capacity partition. Rows: `ARBORA-PTE-R005`.
- **SC-006**: The code step sandbox shows no host file, no network but the run door and no server credential; a missing runtime refuses with the typed code and never degrades silently. Rows: `ARBORA-PTE-R006`.
- **SC-008**: A host whose code step lacks its own network namespace reports `execution.run` `UNAVAILABLE` in health. Rows: `ARBORA-PTE-R008`.
- **SC-009**: A program finds only what its caller could find, and finding never widens the run. Rows: `ARBORA-PTE-R009`.
- **SC-010**: The benchmark reports round trips, tokens and latency for both sides. Rows: `ARBORA-PTE-R010`.
- **SC-011**: Code mode answers the door once for a program of several tool calls while sequential mode answers once per call; the benchmark measures both round trips and wall time over a stubbed door, and a fan-out driver refuses. Rows: `ARBORA-PTE-R011`.

## Assumptions

- The caller presents a verified principal, a tenant binding and the scope `mcp:delegate`; the invoke pipeline owns that check.
- The admitted tool set comes from the caller's authorization projection, the same one `find` and the fleet catalog operations use.
- Tool items carry effect annotations (read, write, destructive) owned by the fleet catalog; this family reads them, never redefines them.
- The program is Python run by the harness code step; the operation contract is runtime-agnostic, so a later runtime changes the code step, not the contract.
- Durable per-run receipts and replay are a later decision; this family stays event-audited in the first slice.

## Why a new spec

Search first, in this repository and by ID prefix in the others:

- `git grep` over `specs/` for `execution.run`, `programmatic`, `composed execution` and `worker` names no operation that runs caller program text over the caller's admitted tools.
- `ARBORA-OPS` ([hosted-api-operations](https://github.com/Knuckles-Team/arbora/tree/main/specs/hosted-api-operations)) owns the served-operation registry conventions and the single invoke pipeline. It does not own a composed execution operation.
- `ARBORA-FLEET` ([fleet-catalog-and-tools](https://github.com/Knuckles-Team/arbora/tree/main/specs/fleet-catalog-and-tools)) owns `fleet.call`, the catalog and the gateway decision path. One call covers one tool; it owns no program text.
- `runs.execution_graph` (`arbora/api/ops/runs.py`) reads an engine run graph, and `program.optimize` (`arbora/api/ops/program.py`) submits an engine optimization job. Neither runs caller program text.
- The engine repository's decision-engine spec names a publish-time topology-shape validation hook. That is a publish-time check, a different capability.
- No repository owns this capability. The family `ARBORA-PTE` is new, and it extends the owned paths above by reuse, not by restatement.

## Scope and interfaces

Owned behavior: the composed execution operation `execution.run` (verb `act`, effect write, audit event, scope `mcp:delegate`, HTTP `POST /api/v1/execution/run`), its admitted-set resolution, per-call governance, budgets, effect boundary and code step isolation.

Public contracts: the operation parameters and result shape, the closed error members this family uses (`POLICY_DENIED`, `UNKNOWN_TOOL`, `SCOPE_REQUIRED`, `TIMEOUT`, `RATE_LIMITED`, `INTERNAL`), and the per-call audit record shape.

Dependencies: the invoke pipeline, the registry admission projection, the fleet gateway decision path and the existing trace and audit writers. No new store, no new deployment unit and no cross-repository contract in this slice.

Non-goals: durable engine-backed receipts and replay, per-tenant concurrent-run caps, the `execution.cancel` operation, a JavaScript runtime, and a discovery operation over the admitted subset. Each is a later slice, named in `plan.md`.

## Traceability

| Label | Rows | Design section | Test ID | Evidence |
|---|---|---|---|---|
| FR-001 | `ARBORA-PTE-R001` | plan.md Phase 1 | T-001 |  |
| FR-002 | `ARBORA-PTE-R002` | plan.md Phase 1 | T-002 |  |
| FR-003 | `ARBORA-PTE-R003` | plan.md Phase 1 | T-003 |  |
| FR-004 | `ARBORA-PTE-R004` | plan.md Phase 1 | T-004 |  |
| FR-005 | `ARBORA-PTE-R005` | plan.md Phase 1 | T-005 |  |
| FR-006 | `ARBORA-PTE-R006` | plan.md Phase 1 | T-006 |  |
| FR-008 | `ARBORA-PTE-R008` | plan.md Phase 1 | T-008 |  |
| FR-009 | `ARBORA-PTE-R009` | plan.md Phase 1 | T-009 |  |
| FR-010 | `ARBORA-PTE-R010` | plan.md Phase 1 | T-010 |  |
| FR-011 | `ARBORA-PTE-R011` | plan.md Phase 1 | T-011 |  |
