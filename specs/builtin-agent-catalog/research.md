# ARBORA-BUILTIN — Research

Governing spec: [spec.md](spec.md). Phase 0 unknowns, their resolutions, and
the readiness record for rows `ARBORA-BUILTIN-R001` to `ARBORA-BUILTIN-R005`.
Versions locked at spec time: arbora `0.1.11`, medulla `3.3.5`, scion-sdk `0.15.1`.

## Grounding

- `arbora/api/domain/agent_host/default_agent.py:75` — `DefaultAgentRegistrar`
  and `run_agent_name` (line 95): the default-agent ensure pattern the built-in
  registrar mirrors (rows `ARBORA-BUILTIN-R002`, `ARBORA-BUILTIN-R003`).
- `arbora/api/ops/agent_library.py:204` — `current_entry`, and `publish_entry`
  (line 251): the served library operations the registrar reuses
  (`ARBORA-BUILTIN-R002`).
- `arbora/mcp_server/server.py:240` — the `bindings={...}` composition dict the
  host services come from (`ARBORA-BUILTIN-R003`).
- `ARBORA-BUILTIN-R005` — `arbora/api/ops/agent_library.py` declares
  `READ_SCOPE = "agent:library-read"` for its served reads: the scope the
  discovery read reuses.
- `ARBORA-BUILTIN-R004` — `arbora/prompts/incident-triage-system.json` is the
  prompt document shape the 21 built-in documents follow.
- `tests/test_installed_content.py:185` — `EXPECTED_GROUPS` topic counts the new
  `builtin-agent: 21` group joins (`ARBORA-BUILTIN-R004`).
- `pyproject.toml:259` — `[tool.setuptools.package-data]` ships every
  `arbora/**/*.json`, so the catalog and the prompt documents need no packaging
  change (`ARBORA-BUILTIN-R001`, `ARBORA-BUILTIN-R004`).
- `ARBORA-HOST-R008.1001` — the default-agent registration this catalog extends.
- `ARBORA-OPS-R912` — the served registry read pattern (`build_read_op`) the
  discovery read reuses (`ARBORA-BUILTIN-R005`).
- `ARBORA-FLEET-R044` — native content publication that serves each prompt
  document as a native MCP prompt (`ARBORA-BUILTIN-R004`).
- `ARBORA-BUILTIN-R005` — `evals/mcp-first-try/tasks/agents-families.yaml`
  must cover every served operation family; the catalog read joins it.

- Closed class set: `arbora/builtin_agents/catalog.py:27` (`ALLOWED_REQUIRES`) holds no food, fitness, inventory or campaign class.
- Existing agents: `ARBORA-BUILTIN-R008` (`fitness-coach`) writes training plans; `ARBORA-BUILTIN-R018` (`household-planner`) plans the calendar of a week; neither reads stock, offers or nutrition targets.
- `ARBORA-BUILTIN-R082` to `ARBORA-BUILTIN-R084` — the `alert-triage` agent extends the catalog for `ARBORA-MONITORING`; `incident-investigator` and `home-infra` are the handoff targets in the catalog data.

## Assumptions

- A-1 Status: resolved-by-fact `arbora/api/domain/agent_host/default_agent.py:75` Decision: ship `builtin-agent` / `builtin.catalog` as free-string role and purpose mirroring the default fleet agent, with no engine change.
- A-2 Status: resolved-by-fact `arbora/api/ops/agent_library.py:204` Decision: reuse the existing `agent:library-read` scope for the discovery read instead of generating a new one.
- A-3 Status: resolved-by-fact `pyproject.toml:259` Decision: ship `catalog.json` and the 21 prompt documents through the existing package-data glob, with no packaging change.
- A-4 Status: resolved-by-fact `arbora/api/domain/agent_host/default_agent.py:95` Decision: add the ensure step as a duck-typed `services.get("builtin_agents")` branch inside `run_agent_name`, so hosts without the binding are untouched.
- A-5: The training plan itself stays with `ARBORA-BUILTIN-R008`. Status: decided D-3. Decision: the diet planner reads its result and never writes a workout.
- A-6: The number of confirmations for a cooked meal. Status: decided D-4. Decision: one receipt per connector write, shown together.

## Gap sweep

- crud: `ARBORA-BUILTIN-R002` owns creation only; the catalog is immutable
  package data and an operator entry is never rewritten, so no update or delete
  path exists.
- consumers: `ARBORA-BUILTIN-R003` is the in-process consumer (the run gate)
  and `ARBORA-BUILTIN-R005` the served consumer (the catalog read); no other
  caller exists yet.
- config: n/a: the catalog ships as package data; no environment variable or
  tenant setting gates it, and an unknown id is a silent no-op.
- docs: `ARBORA-BUILTIN-R004` serves every agent as a prompt document; the
  catalog itself is introduced in `quickstart.md` and the PR description.
- observability: `ARBORA-BUILTIN-R005` — the catalog read is an ordinary served
  operation, so admission audit and operation metrics already cover it; the
  registrar adds no new telemetry surface.
- security-privacy: `ARBORA-BUILTIN-R005` — the read is scope-gated by
  `agent:library-read`; no catalog entry carries private data, the evidence
  strings are public install counts from the community directory snapshot.
- performance: n/a: 21 small JSON records validated once at import; no hot
  path grows and the served read adds no engine round trip.
- deploy: `ARBORA-BUILTIN-R001` — `catalog.json` ships inside the wheel through
  the existing package-data glob; no migration, no connector repository change.
- non-goals: n/a: connector repositories stay untouched, the engine schema is
  unchanged, and the tier assignment of every agent is frozen at spec time.

## Contradictions

- same-repo: none — the ensure-on-name branch was checked against the callers
  of `run_agent_name` (`arbora/api/ops/agents.py::_gate_run_skills`); no caller
  passes a catalog name expecting the old no-op behaviour, and the fleet agent
  name `arbora` is not a catalog id, so its behaviour is unchanged.
- cross-repo-index: none — no connector repository row covers built-in agent
  registration; the connector repositories stay untouched by design, and the
  tier-2 connector tags are requirements recorded as data, not invocations.
- constitution: none — the change is additive: one new package, one new ops
  module, one host binding, one additive branch; no existing contract narrows
  and no admission decision changes.
- ecosystem-boundaries: none — the catalog is host-shipped data served through
  the existing content publication (`ARBORA-FLEET-R044`) and the existing
  library operations; it reaches no ecosystem boundary the host does not
  already own.

## Alternatives

- Ship the agents as connector packs. Rejected: the goal is a tier split
  inside arbora core and the host, and the connector repositories must stay
  untouched for this delivery.
- Register every built-in agent at server startup. Rejected: startup would
  write tenant records with no caller present; ensure-on-run keeps every write
  caller-scoped, idempotent and auditable.
- Serve the catalog through the agent library read. Rejected: library entries
  are tenant records written per caller, while the catalog is package data that
  must be readable before any tenant write exists.
- One shared prompt document for all built-in agents. Rejected: each document's
  `serves` field is `Agent:<agent_id>`, so a shared document cannot name every
  agent it serves.

- One grouped confirmation for three connectors. Rejected: a person could then approve a stock change without seeing it, and a receipt binds one operation.
- An agent per connector pair. Rejected: the pairs multiply and repeat the same rules.

## Review

- Author: the implementation agent of branch `feat/builtin-agent-catalog`
- Reviewer: independent review subagent (general agent, read the full diff; session `ses_db4caa35dffeU9g3CZheOvc2jK`)
- R-1: the coupling gate refused the first layout — unit `builtin_agents` was named in no layer and `api` ↔ `builtin_agents` formed an import cycle (the hook counts function-local imports). The registrar moved into the `api` unit as `arbora/api/domain/agent_host/builtin_agent.py`; the catalog package stayed data-only and joined the foundation layer. Closed by: `ARBORA-BUILTIN-R002`.
- R-2: a non-object catalog record raised `AttributeError` instead of `CatalogError` because the message built `record.get(...)` before the type check; the check now precedes the message, and a non-object prompt document is refused the same way. Closed by: `ARBORA-BUILTIN-R001`.
- R-3: the served read had no direct refusal test for a caller lacking `agent:library-read`; `tests/builtin_agents/test_ops.py` now proves the pipeline's `require_scopes` step refuses it with `SCOPE_REQUIRED` before any effect. Closed by: `ARBORA-BUILTIN-R005`.
- R-4: the composition test docstring still said 29 prompts after the count grew to 46; updated. Closed by: `ARBORA-BUILTIN-R004`.
- Verdict: the review verified ensure semantics (`NOT_FOUND` → create, existing entry untouched, other refusals propagate), the additive duck-typed run gate, handler naming, scope reuse and catalog consistency (17 agents, 20 templates, no id clashes, every prompt document present); the four items above were the only findings and all are closed.

## Decisions

- D-1: Three agents and not one: diet, home and outreach differ in capabilities, privacy class and approvals. Pantry, parts and assets share one agent, because each question there crosses the inventories.
- D-2: The agents hold no arithmetic. Every score, shortage, target and eligibility comes from an engine rule.
- D-3: Workouts stay with the fitness coach. The diet planner owns targets, meals and intake.
- D-4: Each connector write has its own receipt. The run shows the receipts of one phase together. Design of `ARBORA-BUILTIN-R090`: the owner is `arbora/builtin_agents`; the state is the use-case run; there is no special case.
- D-5: Gap sweep of this extension: crud: `ARBORA-BUILTIN-R090.5`; consumers: `ARBORA-BUILTIN-R090.9`; config: `ARBORA-BUILTIN-R090.7`; docs: n/a: the prompt documents and the catalogue rows of the organization describe the use cases; observability: `ARBORA-BUILTIN-R090.8`; security-privacy: `ARBORA-BUILTIN-R090.8`; performance: n/a: the agents run bounded steps under the run limits of the host; deploy: n/a: the catalog ships with the package; non-goals: n/a: no order is placed and no advice of a professional is given.
