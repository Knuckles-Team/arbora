# ARBORA-BUILTIN — Implementation plan

Governing spec: [spec.md](spec.md). Rows: [requirements.md](requirements.md).

## Summary

The primary requirement is a validated built-in agent catalog that the host
registers per tenant and serves as a read. The chosen approach reuses three live
owners: the `DefaultAgentRegistrar` pattern of
`arbora/api/domain/agent_host/default_agent.py` for graph-record registration,
`arbora/api/ops/agent_library.py::current_entry` / `publish_entry` for the engine
writes, and the scion-sdk content registration behind `arbora/content.py` for
prompt serving. New code is one data module (`arbora/builtin_agents/`), one ops
module (`arbora/api/ops/builtin_agents.py`), seventeen prompt documents and two
additive edits (`server.py` bindings, `run_agent_name`). The live caller for
registration is the served `agents.run` path; the live caller for discovery is
the registry `invoke` path.

## Technical Context

- **Language/Version**: Python 3.14 (the locked interpreter of `pyproject.toml`).
- **Primary Dependencies**: this package (`arbora`), `medulla` (engine
  `AgentLibraryEntryDraft` schema), `scion-sdk` (content registration),
  `pydantic` (params and result models), `fastmcp` (prompt serving).
- **Storage**: engine `AgentLibrary` graph records, tenant-scoped; catalog data
  is package data (`arbora/builtin_agents/catalog.json`), shipped by the
  `[tool.setuptools.package-data]` `**/*.json` rule.
- **Testing**: pytest with `pytest.mark.spec` bindings; unit level for catalog
  and registrar against the `FakeLibrary` double, served level for the registry
  declaration and the installed-content prompt counts.
- **Target Platform**: POSIX/Linux deployable composition; the host runs the MCP
  server, the HTTP API and A2A from one process.
- **Project Type**: library and service (served operations plus package data).
- **Performance Goals**: catalog import validates 37 records in well under one
  second; `ensure` of one named agent performs one engine read and at most one
  write.
- **Constraints**: no engine schema change; fail closed on malformed data; never
  rewrite an operator entry; no new scope beyond `agent:library-read`; sentence
  length per the organization wording standard.
- **Scale/Scope**: 21 agents (5 tier-1, 16 tier-2) and 20 templates per tenant;
  registration is once per tenant per agent.

## Constitution Check

- Spec standard (org): pass — one owning spec (rows `ARBORA-BUILTIN-R001` to
  `ARBORA-BUILTIN-R005`), rows cited in `Spec:` trailers, computed state only,
  no `status.json` written.
- Ecosystem boundaries (org): pass — every part is arbora-owned: registry
  operations, host composition, package content; no fact, run-loop or protocol
  change; the engine keeps every decision.
- Wording standard (org): pass — short sentences with `must`, `should` or `may`.
- R-I one door, no policy table: pass — the catalog is package data, not a
  policy table; every write goes through the served library operations as the
  verified caller; the run gate still reads the entry from the engine.
- R-II every module reachable from a production caller: pass —
  `arbora/builtin_agents/` is reached by the `server.py` composition and the ops
  module; `arbora/api/ops/builtin_agents.py` is reached by `registry_factory`.
- R-III public specs and core skills complete: pass — this spec names no private
  path or ledger; no core skill changes, so `check-core-skills` stays green.

## Project Structure

```
specs/builtin-agent-catalog/                  (new)
  spec.md, requirements.md, plan.md, test-spec.md, tasks.md,
  research.md, data-model.md, quickstart.md, checklists/requirements.md
arbora/builtin_agents/                         (new)
  __init__.py                                 (new)
  catalog.json                                (new)
  catalog.py                                  (new)
arbora/api/domain/agent_host/builtin_agent.py (new)
arbora/api/ops/builtin_agents.py              (new)
arbora/prompts/builtin-<agent_id>.json         (new, 21 files)
arbora/api/ops/registry_factory.py             (edit: one import)
arbora/mcp_server/server.py                    (edit: one binding)
arbora/api/domain/agent_host/default_agent.py (edit: additive branch)
tests/builtin_agents/                         (new)
  test_catalog.py, test_registrar.py, test_run_gate.py, test_ops.py
tests/test_installed_content.py                (edit: EXPECTED_GROUPS)
specs/README.md                                (edit: index rows)
```

## Phase 0: Research

Four unknowns bounded the design; each is resolved in [research.md](research.md):
the engine draft schema for library entries, the availability of the
`agent:library-read` scope, the prompt-document contract enforced by the
installed-content tests, and the packaging rule that ships new JSON data files.

## Phase 1: Design

- **Owner:** arbora owns the catalog, the registrar, the run-gate branch, the
  prompt documents and the discovery read. The engine (medulla) owns every
  stored entry and every refusal; meristem owns the run loop and consumes the
  entry unchanged.
- **Cohesion:** one package `arbora/builtin_agents` holds the data and its
  validation plus the registration behaviour; the served read lives with the
  other ops modules so the registry treats it like any operation.
- **Dependency direction:** the `arbora/builtin_agents` package is data-only
  and imports nothing internal (the coupling policy names it in the
  foundation layer); the registrar `arbora/api/domain/agent_host/builtin_agent.py`
  lives in the `api` unit and imports `catalog.py` plus the public helpers of
  `arbora/api/ops/agent_library.py`; the ops module imports the package;
  `server.py` imports the registrar. No cycle exists.
- **Interface depth:** two frozen records and one loader are the new interface;
  their call sites are `arbora/mcp_server/server.py` (composition) and
  `arbora/api/ops/builtin_agents.py` (served read), plus
  `arbora/api/domain/agent_host/default_agent.py` (run gate). The registrar
  reuses `current_entry` and `publish_entry`; no parallel engine client exists.
- **Special cases:** an unknown named agent skips the catalog and keeps the
  engine's `attestation_source_unavailable` refusal; an operator entry wins over
  the catalog and is never rewritten; a `NOT_FOUND` refusal is the only refusal
  the registrar treats as "create".
- **State:** arbora holds no catalog state at runtime; the tenant state is the
  engine's `AgentLibrary` entries; the package data is immutable after import
  validation.
- **Environment:** the catalog imports at module load, so a malformed file
  fails the host at startup (fail closed); the discovery read needs no engine,
  so it serves on every composed host.

Data flow: `agents.run` names an agent → `run_agent_name` → the `builtin_agents`
host service → `current_entry` → on `NOT_FOUND`, `publish_entry` with the
catalog-built item → the attestation gate reads the entry like any agent's.
Discovery: MCP `find` → registry `invoke` → `builtin.agents.list` → catalog
records. Prompts: MCP `prompts/list` → scion-sdk content registration →
`arbora/prompts/builtin-<agent_id>.json`. Failure modes: engine unavailable →
`UNAVAILABLE` from the existing operation path; malformed catalog →
`CatalogError` at import; both refuse rather than degrade.

## Phase 2: Task approach

`tasks.md` orders the rows producer first: the catalog data and validation land
before the registrar and the composition that consume them; prompt documents
land with the catalog because validation requires them; the served read lands
last because it exposes the finished catalog. Tasks T002 and T003 run in
parallel with each other but both precede T004. Every task names its row.

## Complexity Tracking

None. The check passed; no simpler alternative was rejected.

## Build contract

The change must meet the repository gates with their exact commands:

- `uvx --from pre-commit==4.6.0 pre-commit run --files $(git diff --name-only origin/main...HEAD)`
  covers ruff check and format, vulture, codespell, bandit, complexity, coupling,
  secrets, trailing whitespace and the spec-templates sync.
- `uvx pre-commit run spec --all-files` (pipelines-hook spec) enforces the spec
  standard, row completeness and `Spec:` trailers on the pre-push stage.
- `python3 scripts/check_wiring.py orphans` keeps every new module reachable.
- `python3 scripts/check_public_specs.py` keeps the public spec self-contained.
- `uv run pytest tests/builtin_agents tests/agent_host tests/test_installed_content.py -q`
  is the focused proof; the full suite belongs to the main-branch gates.
- No scanner gaming: no `noqa`, `type: ignore`, skip, xfail or whitelist entries.

## Production caller chain

Registration: HTTP or MCP `agents.run` → `arbora/api/http/routes.py::make_endpoint`
/ `arbora/api/mcp/verbs.py::_invoke_and_render` →
`arbora/api/invoke/pipeline.py::invoke` → `arbora/api/ops/agents.py::handle_agent`
→ `_gate_run_skills` (line ~336) → `arbora/api/domain/agent_host/default_agent.py::run_agent_name`
→ `arbora/api/domain/agent_host/builtin_agent.py::BuiltinAgentRegistrar.ensure` →
`arbora/api/ops/agent_library.py::current_entry` / `publish_entry` → engine
`AgentLibrary` (medulla). Composition: `arbora/mcp_server/server.py` bindings
dict (line ~241, beside `default_agent`).

Discovery: MCP `find` lists the operation → registry `invoke` →
`arbora/api/ops/builtin_agents.py::handle_builtin_agents_list` →
`arbora/builtin_agents/catalog.py` records. No obsolete path is deleted; the
`default_agent` service and `run_agent_name` default branch keep their behaviour.

## Cross-repo seams

- The optimisation job that trains a built-in agent (`MEDULLA-DECISION-ENGINE-R810`): [contracts/builtin-training-optimisation.md](contracts/builtin-training-optimisation.md).
