# ARBORA-PTE — Implementation plan

Governing spec: [spec.md](spec.md). Rows: [requirements.md](requirements.md).

## Summary

The primary requirement is `ARBORA-PTE-R001`: one operation runs caller-supplied program text over exactly the caller's admitted tool set and returns the composed result with per-call audit records. Every run of an agent calls tools in the same way. The program tool of the harness runs the text in a closed process, and each call inside takes the one governed way of arbora. The live callers are the MCP door (`act`) and the HTTP surface (`POST /api/v1/execution/run`). The existing owners are the invoke pipeline, the registry admission projection and the fleet gateway. The reuse candidates found by searching the code first are the registry factory module enumeration, the `fleet.call` operation entry, the `FleetCaller` decision helper, the three existing audit writers and the capacity partition limiter.

## Technical Context

- **Language/Version**: Python 3.12 floor, 3.14 standard (the repository's `requires-python` and the organization article XV).
- **Primary Dependencies**: pydantic for the models; the invoke pipeline, the registry and the fleet gateway; the program tool and its closed processes come from the harness, with one interpreter package that the harness brings.
- **Storage**: N/A — no new store; audit records flow through the existing trace and audit writers.
- **Testing**: pytest; each row binds its test through the repository's spec-mark convention, and the row tests run as the served proof.
- **Target Platform**: the existing arbora service runtime on Linux containers; the program runs in a closed process of the harness on the same host.
- **Project Type**: service — one operation family inside arbora, no new deployment unit.
- **Performance Goals**: every run ends within its wall-clock budget; the call cap, output cap and memory limit are enforced host-side and measured by the row tests.
- **Constraints**: no new store, no policy table and no second decision path; budgets may lower a caller's ceiling, never raise it; the operation contract is runtime-agnostic while the first slice runs Python only.
- **Scale/Scope**: one operation and every run of an agent; the cancel operation is a later slice.

## Constitution Check

- **I. One owner per concept**: Pass — one operation owns composed execution; every decision reads from the existing owners.
- **II. Extend before you create**: Pass — the rows reuse the invoke pipeline, registry projection, fleet gateway and audit writers; the search record sits in spec.md.
- **III. Specs describe the current state only**: Pass — the rows name the operation as it will exist once landed; later slices carry the state changes.
- **IV. Requirements are neutral and controlled**: Pass — no vendor, project or comparison target is named anywhere in this family.
- **V. Hard cutover, no legacy path**: Pass — the run door, the run credential and the dry run leave with the change.
- **VI. Names carry no version suffix**: Pass — `execution.run` and the family token carry no version.
- **VII. One engine, no second database, no sync**: Pass — no store; audit records flow through the existing writers.
- **VIII. Ask the graph, not a bespoke operation**: Pass — the operation composes admitted tools; it holds no fact of its own.
- **IX. Connectors depend on the SDK and are called through arbora**: Pass — no connector change; calls route through the fleet gateway.
- **X. Every ontology class rolls up to the core**: Pass — no new ontology class; the run reuses the existing trace shape.
- **XI. Code stays small, simple and unduplicated**: Pass — one operation module, no duplicated decision path and no runner of arbora.
- **XII. No ratchets and no suppressions**: Pass — the Build contract names the gates without exceptions.
- **XIII. Zero flakes**: Pass — the budget tests bound timing and assert settlement, not wall-clock luck.
- **XIV. Compile first, then review**: Pass — the implementation commits carry the repository type and lint gates.
- **XV. Python 3.14 standard, 3.12 floor**: Pass — the operation module targets the repository floor.
- **XVI. Install and deploy only from published releases**: Pass — no new image; the program tool comes from the released harness.
- **XVII. Publish the gate's tool before the gate**: Pass — the row tests land with their producer tasks.
- **XVIII. Landed means reachable**: Pass — the operation registers through the factory the served registry already enumerates.
- **XIX. A tag push publishes, with no manual approval**: Pass — no release change in this family.
- **XX. Secrets are never traced or logged**: Pass — audit carries digests and counts; secrets stay host-side (row R006).
- **XXI. Public files stay portable and neutral**: Pass — the family holds no private reference, host or local path.
- **R-I. One door, no policy table**: Pass — the operation serves from the registry; every decision reads from the engine and the gateway.
- **R-II. Every module is reachable from a production caller**: Pass — the served registry reaches the operation module; the handler and each run reach the program tool.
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
arbora/api/ops/composed_execution.py    existing — operation entry, params/result models, handler
arbora/agent_runs.py                    existing — each run gets the program tool
arbora/api/ops/registry_factory.py      existing — the module tuple enumerates the new module
tests/execution/                        new — the tests of the rows
```

## Phase 0: Research

No unknowns. The design search named every owner, reuse candidate, boundary and gate before drafting; the findings sit in spec.md "Why a new spec" and in the rows' Shape sentences.

## Phase 1: Design

- **Owner:** arbora owns the operation, the admitted tools, the bounds and the questions to a person. The harness owns the program tool, the closed process and the count of the calls. The fleet gateway owns the authority of each tool call.
- **Cohesion:** the operation and the runs use one program tool. Arbora adds no second place that runs a program.
- **Dependency direction:** the operation module imports the registry and the harness. The program imports nothing of arbora and knows only the functions that it was given.
- **Interface depth:** one tool for the model and one operation for a caller. Each call inside goes through `_call_native_intent` or the invoke pipeline.
- **Special cases:** without a closed process nothing runs. A held call waits in its place, and a long wait is put aside with the checkpoint of the run.
- **State:** the program and its variables live in the process. The list of the calls lives in the record of the run, so a restart repeats none.
- **Environment:** the process has no variables, no files and no network. Arbora adds a secret at the call.

Data flow: the model sends the text of a program. The harness runs it, and each function call goes to arbora with the id of the program and a number. Arbora judges the call, asks the person when needed, sends it and records it. The model gets the result, the printed text and the list of the calls.

Failure modes: the table in test-spec.md names them for each row.

**Later.** The operation `execution.cancel` and another language for programs are outside of these rows.

## Phase 2: Task approach

Tasks derive from the rows, producer first: the program tool in each run, then the questions and the wait, then the operation in its new form, then the measure of the saving. Each task names exactly one row, and the test of a row lands with it.

## Complexity Tracking

none. The constitution check passed on every article; no departure is recorded, and the rows carry the proof.

## Build contract

The spec PR must pass: `python3 scripts/check_public_specs.py`, the commit-stage hooks (`uvx --from pre-commit==4.6.0 pre-commit run --files <paths>`), the pre-push stage (`pre-commit run --hook-stage pre-push`), and the pipelines `spec` group (spec-standard, plan-conformance, contract-coverage, spec-decomposition, spec-status, spec-trailers, spec-family-coverage). The implementation commits must pass the repository's ruff, mypy, coupling and complexity gates with no suppression and no ratchet, plus `uv lock --check` when a dependency changes; slice 1 changes none. Each row's test binds the row through the repository's spec-mark convention and runs under `uv run pytest tests/execution`. No row may use a suppression, a whitelist or a ratchet.

## Production caller chain

MCP: the `act` verb in `arbora/api/mcp/verbs.py` → the invoke pipeline `arbora/api/invoke/pipeline.py::invoke` → `arbora/api/ops/composed_execution.py::handle_execution_run` → the program tool of the harness. HTTP: `POST /api/v1/execution/run` into the same pipeline. Runs: `arbora/agent_runs.py` → the harness → the program tool. Each call inside: the program tool → the governed intent call of arbora → the operation. Paths that leave with the change: `arbora/execution/run_door.py`, `arbora/execution/program_envelope.py` and `arbora/execution/code_step_probe.py`.

## Cross-repo seams

- `contracts/harness-program-tool.md`: arbora uses the program tool of the harness (`MERISTEM-RUN-R037` and its children). The program runs there, never in arbora, and each call inside comes back to arbora.

### Amendments

#### 2026-12-11 — R011 code-mode benchmark against sequential calls

The family's code-mode benchmark row lands as `ARBORA-PTE-R011`, the next free row ID: this family already names R007 for the run credential and R010 for the operator-facing composition benchmark, and those rows stand. The benchmark compares code mode — one program calling several tools in one `execution.run` — against sequential `fleet.call` for the same tools, measuring the door round trips and the wall time each mode costs over a stubbed door. The benchmark drives the `execution.run` request at the transport boundary and never stubs production code. The sequential side enters through the production client path with its registry-digest check. The benchmark harness lives with its test; no production module is added.

#### 2026-12-11 — R011 served verification wired to the registered operation

The branch cut its code-mode benchmark before `execution.run` was registered, so the benchmark drove the request at the transport boundary with a hand-built payload. The operation is registered on main, and the served verification is wired to it: the code-mode side builds its request with the registered operation's own params model, `ProgramRunParams`, and sends it through the production client path; the stubbed door validates the served `execution.run` params against the registered model before answering; the test asserts the operation resolves from the production registry. The program moves to the registered interface style, `server/tool` names, and the sequential side splits each name into `fleet.call`.
