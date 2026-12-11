# ARBORA-PTE — Implementation plan

Governing spec: [spec.md](spec.md). Rows: [requirements.md](requirements.md).

## Summary

The primary requirement is `ARBORA-PTE-R001`: one operation runs caller-supplied program text over exactly the caller's admitted tool set and returns the composed result with per-call audit records. The chosen approach adds one operation module to the existing registry, reuses the single invoke pipeline for every boundary decision, and hands the program text to the harness code step, whose disposable sandbox runs it while every call returns through the run's door. The live callers are the MCP door (`act`) and the HTTP surface (`POST /api/v1/execution/run`). The existing owners are the invoke pipeline, the registry admission projection and the fleet gateway. The reuse candidates found by searching the code first are the registry factory module enumeration, the `fleet.call` operation entry, the `FleetCaller` decision helper, the three existing audit writers and the capacity partition limiter.

## Technical Context

- **Language/Version**: Python 3.12 floor, 3.14 standard (the repository's `requires-python` and the organization article XV).
- **Primary Dependencies**: pydantic for the parameter and result models; the existing invoke pipeline, registry and fleet gateway; the harness code step and its program sandbox come from meristem, which arbora already depends on; the run door uses the standard library only, so no new runtime dependency lands.
- **Storage**: N/A — no new store; audit records flow through the existing trace and audit writers.
- **Testing**: pytest; each row binds its test through the repository's spec-mark convention, and the row tests run as the served proof.
- **Target Platform**: the existing arbora service runtime on Linux containers; the program runs in the harness code step's disposable sandbox on the same host.
- **Project Type**: service — one operation family inside arbora, no new deployment unit.
- **Performance Goals**: every run ends within its wall-clock budget; the call cap, output cap and memory limit are enforced host-side and measured by the row tests.
- **Constraints**: no new store, no policy table and no second decision path; budgets may lower a caller's ceiling, never raise it; the operation contract is runtime-agnostic while the first slice runs Python only.
- **Scale/Scope**: one operation and six rows; per-tenant concurrent-run caps and the cancel operation are later slices.

## Constitution Check

- **I. One owner per concept**: Pass — one operation owns composed execution; every decision reads from the existing owners.
- **II. Extend before you create**: Pass — the rows reuse the invoke pipeline, registry projection, fleet gateway and audit writers; the search record sits in spec.md.
- **III. Specs describe the current state only**: Pass — the rows name the operation as it will exist once landed; later slices carry the state changes.
- **IV. Requirements are neutral and controlled**: Pass — no vendor, project or comparison target is named anywhere in this family.
- **V. Hard cutover, no legacy path**: Pass — the family adds one operation and replaces no existing path.
- **VI. Names carry no version suffix**: Pass — `execution.run` and the family token carry no version.
- **VII. One engine, no second database, no sync**: Pass — no store; audit records flow through the existing writers.
- **VIII. Ask the graph, not a bespoke operation**: Pass — the operation composes admitted tools; it holds no fact of its own.
- **IX. Connectors depend on the SDK and are called through arbora**: Pass — no connector change; calls route through the fleet gateway.
- **X. Every ontology class rolls up to the core**: Pass — no new ontology class; the run reuses the existing trace shape.
- **XI. Code stays small, simple and unduplicated**: Pass — one operation module, one door-side package, no duplicated decision path and no arbora-side runner.
- **XII. No ratchets and no suppressions**: Pass — the Build contract names the gates without exceptions.
- **XIII. Zero flakes**: Pass — the budget tests bound timing and assert settlement, not wall-clock luck.
- **XIV. Compile first, then review**: Pass — the implementation commits carry the repository type and lint gates.
- **XV. Python 3.14 standard, 3.12 floor**: Pass — the run door and the operation module target the repository floor.
- **XVI. Install and deploy only from published releases**: Pass — no new package or image; the code step comes from the released harness.
- **XVII. Publish the gate's tool before the gate**: Pass — the row tests land with their producer tasks.
- **XVIII. Landed means reachable**: Pass — the operation registers through the factory the served registry already enumerates.
- **XIX. A tag push publishes, with no manual approval**: Pass — no release change in this family.
- **XX. Secrets are never traced or logged**: Pass — audit carries digests and counts; secrets stay host-side (row R006).
- **XXI. Public files stay portable and neutral**: Pass — the family holds no private reference, host or local path.
- **R-I. One door, no policy table**: Pass — the operation serves from the registry; every decision reads from the engine and the gateway.
- **R-II. Every module is reachable from a production caller**: Pass — the served registry reaches the operation module; the handler reaches the run door and the program envelope.
- **R-III. Public specs and core skills are complete and self-contained**: Pass — this family passes `check-public-specs`; no skill change lands here.

## Project Structure

```
specs/programmatic-tool-execution/       new — this spec family
  spec.md                               new
  requirements.md                         new
  plan.md                                 new (this file)
  tasks.md                                new
  test-spec.md                            new
  checklists/requirements.md              new
arbora/api/ops/composed_execution.py    new (S1) — operation entry, params/result models, handler
arbora/execution/                       new — door side of a composed run
  __init__.py                             new
  program_envelope.py                     new — wraps the program into the code step's script
  run_door.py                             new — the run's loopback door and run credential
arbora/api/ops/registry_factory.py      existing — the module tuple enumerates the new module
tests/test_execution_run_*.py            new (S1) — one test file per row
```

## Phase 0: Research

No unknowns. The design search named every owner, reuse candidate, boundary and gate before drafting; the findings sit in spec.md "Why a new spec" and in the rows' Shape sentences.

## Phase 1: Design

- **Owner:** arbora owns the operation contract, the admitted-set resolution, the budgets, the effect boundary, the run door and the run credential. The harness code step owns running the program and its sandbox. The fleet gateway owns each tool call's authority; the registry owns admission; the invoke pipeline owns validation, authorization and the outcome envelope.
- **Cohesion:** the new code sits in two units with one reason each: `arbora/api/ops/composed_execution.py` (the served operation) and `arbora/execution/` (the door side of a run). Neither holds a decision the existing owners do not own.
- **Dependency direction:** the operation module imports the registry, the caller context and the fleet gateway; the run door imports nothing from the served surface and calls the gate the handler gives it; the script imports no arbora module. The only crossing is the run door, which admits only the run credential.
- **Interface depth:** deep by construction — one operation entry point (`execution.run`) serves both caller surfaces (`arbora/api/mcp/verbs.py` and `arbora/api/http/routes.py`), and every in-program call site routes through the one gateway decision path (`arbora/api/ops/_common.py::FleetCaller`). The run door is the single boundary between program text and the fleet.
- **Special cases:** fail closed everywhere — an unavailable policy refuses, a registry digest mismatch refuses, a missing code step or sandbox layer refuses `UNAVAILABLE`, and a never-settling call settles when the door closes. A memory end classifies distinctly from a wall-clock timeout, and the sandbox is disposed and the door closed in `finally` on every exit path.
- **State:** the run is ephemeral in this slice: admitted set, budget counters, the in-flight call table and captured logs live in the run, and nothing is journaled to a store. Durable receipts and replay are a later decision.
- **Environment:** the harness code step's disposable sandbox per run — no host file, no network but the run door, and an environment of only the door address and the run credential. Secrets are injected host-side at call time by the gateway path; the script's stdout carries only its one result envelope.

Data flow: the caller presents program text, an optional requested tool subset and budgets; the handler computes the admitted set, generates the interface text for the admitted subset, opens the run door and hands the script to the harness code step. The script sends each call to the run door; the host answers each through the fleet gateway, records one tool-call record per call, and returns the composed result, logs, per-call records and run identifiers.

Failure modes: refusal before spawn (policy, admission, scope) returns the closed error member and spawns nothing; refusal mid-run (call-time authority, capacity, approvals) settles the call and lets the program continue or end per its own logic; budget expiry ends the sandbox, settles in-flight calls and leaves no process; a script that ends abnormally classifies as an internal failure with the run identifiers attached.

**Later.** These slices are deliberately outside the six rows: per-tenant concurrent-run caps and the `execution.cancel` operation; durable engine-backed receipts and replay, which would name an engine seam as its own row; a JavaScript runtime behind the same run door, since the operation contract is runtime-agnostic; and a discovery operation over the admitted subset — the first slice generates interface text for the requested ∩ admitted set only.

## Phase 2: Task approach

Tasks derive from the rows, producer first: the operation entry and its registration land before the admission, governance, budget, effect and isolation behaviour that rides them. Each task names exactly one row, each `[P]` task may run in parallel with its siblings, and each row's test lands with its producer task. The user stories order the work: story 1 carries the operation and admission, story 2 carries governance, effects and audit, story 3 carries budgets and isolation. The slice order after this spec is S1 (operation, admission, code step, audit), S2 (budgets, caps, cancel), S3 (effect hardening), S4 (provenance and discovery); the later items stay as named above.

## Complexity Tracking

none. The constitution check passed on every article; no departure is recorded, and the rows carry the proof.

## Build contract

The spec PR must pass: `python3 scripts/check_public_specs.py`, the commit-stage hooks (`uvx --from pre-commit==4.6.0 pre-commit run --files <paths>`), the pre-push stage (`pre-commit run --hook-stage pre-push`), and the pipelines `spec` group (spec-standard, plan-conformance, contract-coverage, spec-decomposition, spec-status, spec-trailers, spec-family-coverage). The implementation commits must pass the repository's ruff, mypy, coupling and complexity gates with no suppression and no ratchet, plus `uv lock --check` when a dependency changes; slice 1 changes none. Each row's test binds the row through the repository's spec-mark convention and runs under `uv run pytest tests/test_execution_run_*.py`. No row may use a suppression, a whitelist or a ratchet.

## Production caller chain

MCP: the `act` verb in `arbora/api/mcp/verbs.py` → the single invoke pipeline `arbora/api/invoke/pipeline.py::invoke` → the handler `arbora/api/ops/composed_execution.py::handle_execution_run` (planned) → the harness code step and its program sandbox → each call back through `arbora/execution/run_door.py`. HTTP: `arbora/api/http/routes.py` serves `POST /api/v1/execution/run` into the same invoke pipeline. Every in-program call: the bridge → `arbora/api/ops/_common.py::FleetCaller.decision` → the fleet gateway → the child tool. Effect boundary: the gateway's capacity partition and item-annotation classification in `arbora/api/domain/fleet/throttle_service.py` and `arbora/api/ops/fleet.py`. Audit boundary: `arbora/security/audit_event.py::audit_event` (operation level), `arbora/api/invoke/audit.py::run_audit_event` (run level), `arbora/observability/trace_ontology.py::tool_call_properties` (per call). Obsolete paths to delete: none — the family adds one operation and replaces no existing path.

## Cross-repo seams

- `contracts/harness-code-step.md`: arbora `ARBORA-PTE-R006` consumes the harness code step (`MERISTEM-HARNESS-CYCLE-R097`) and its program sandbox (`MERISTEM-HARNESS-CYCLE-R103`). The program runs there, never in arbora; every script call returns through arbora's door. `ARBORA-PTE-R007` carries the run credential to the script through the sandbox's environment allowlist.

### Amendments

#### 2026-12-11 — R011 code-mode benchmark against sequential calls

The family's code-mode benchmark row lands as `ARBORA-PTE-R011`, the next free row ID: this family already names R007 for the run credential and R010 for the operator-facing composition benchmark, and those rows stand. The benchmark compares code mode — one program calling several tools in one `execution.run` — against sequential `fleet.call` for the same tools, measuring the door round trips and the wall time each mode costs over a stubbed door. The benchmark drives the `execution.run` request at the transport boundary and never stubs production code. The sequential side enters through the production client path with its registry-digest check. The benchmark harness lives with its test; no production module is added.

#### 2026-12-11 — R011 served verification wired to the registered operation

The branch cut its code-mode benchmark before `execution.run` was registered, so the benchmark drove the request at the transport boundary with a hand-built payload. The operation is registered on main, and the served verification is wired to it: the code-mode side builds its request with the registered operation's own params model, `ProgramRunParams`, and sends it through the production client path; the stubbed door validates the served `execution.run` params against the registered model before answering; the test asserts the operation resolves from the production registry. The program moves to the registered interface style, `server/tool` names, and the sequential side splits each name into `fleet.call`.
