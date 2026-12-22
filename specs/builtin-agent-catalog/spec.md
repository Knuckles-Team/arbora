# ARBORA-BUILTIN — Built-in agent catalog

Owner: arbora. Cross-repo IDs: none (every part is arbora-owned).
Public provenance: use-case evidence from the public community directory
(2,396 listed bots, snapshot 2026-12-06); the directory
publishes each bot's rank, category, description and install count.

## Delivery mapping

Component: Built-in agent catalog
Part: arbora.host — Host Composition

Depends-on: `ARBORA-HOST-R008.1001` (default fleet agent registration),
`ARBORA-OPS-R912` (agent library and prompt-library operations),
`ARBORA-FLEET-R044` (native content serving).

References: [arbora-development skill](../../arbora/skills/arbora-development/SKILL.md),
[ecosystem boundaries](https://github.com/Knuckles-Team/pipelines/blob/main/reference/ecosystem-boundaries.md).

Code: ../../arbora/builtin_agents/ (new), ../../arbora/api/ops/builtin_agents.py (new),
../../arbora/prompts/builtin-*.json (new), ../../arbora/mcp_server/server.py (edit),
../../arbora/api/domain/agent_host/default_agent.py (edit),
../../arbora/api/ops/registry_factory.py (edit)

## User Scenarios & Testing

### User Story 1 - An operator runs a built-in agent by name (Priority: P1)

An operator wants a capable agent out of the box, without authoring one first. The
host ships a catalog of built-in agents, so a run can name one and get a working
agent immediately.

**Acceptance Scenarios**:

1. **Given** a host composed with an engine and the builtin catalog, **When** a run
   names agent `fleet-ops`, **Then** its library entry is ensured for the caller's
   tenant before the attestation gate reads it.
2. **Given** the same host, **When** a second run names the same agent, **Then** the
   entry is unchanged and no second publish occurs.
3. **Given** an operator published their own entry for a catalog agent id, **When**
   the host ensures the catalog, **Then** the operator entry is never rewritten.

### User Story 2 - An operator discovers the catalog and its templates (Priority: P1)

An operator wants to see which built-in agents exist, what each needs, and which
starting templates the forge agent can spawn from.

**Acceptance Scenarios**:

1. **Given** a verified caller holding `agent:library-read`, **When** it invokes
   `builtin.agents.list`, **Then** the result carries every tier-1 and tier-2 agent
   definition and every tier-3 forge template.
2. **Given** the same caller, **When** it invokes `builtin.agents.list` with
   `tier: 1`, **Then** only the five core agents are returned and no templates.
3. **Given** a caller without the scope, **When** it invokes the operation, **Then**
   the pipeline refuses before the handler runs.

### User Story 3 - The forge agent spawns from a template (Priority: P2)

An operator wants a niche agent (a fishing-conditions buddy, a scripture guide).
The forge agent starts from a vetted template with public provenance instead of a
blank page.

**Acceptance Scenarios**:

1. **Given** a forge run, **When** the operator names a niche, **Then** the forge
   agent reads the template seeds through `builtin.agents.list` and drafts the new
   agent from the matching template.
2. **Given** a template seed, **When** it is served, **Then** it names its source
   bot, rank and install count from the public directory.

### User Story 4 - Every built-in agent owns a served prompt (Priority: P2)

An operator or harness wants the exact system prompt each built-in agent runs on,
served by the host like every other prompt.

**Acceptance Scenarios**:

1. **Given** the installed package, **When** a client lists prompts, **Then** each
   `builtin-<agent_id>` prompt is served with topic `builtin-agent` and the
   `systemPromptFor` meta naming its agent.
2. **Given** a catalog entry, **When** its prompt document is checked, **Then** the
   directive names the intent tools the agent may use.

### User Story 5 - An alert is triaged by a named built-in agent (Priority: P1)

An operator wants an agent that reads alerts and warnings, gathers evidence and proposes a fix, so a person reviews findings.

**Acceptance Scenarios**:

1. **Given** the catalog, **When** a client lists the agents, **Then** `alert-triage` is a tier-1 agent.
2. **Given** a deep code question, **When** the agent needs it, **Then** it hands the question to `incident-investigator` and writes nothing itself.

### Edge Cases

- A run naming an agent id outside the catalog behaves exactly as before: the
  engine's attestation gate refuses a missing entry with
  `attestation_source_unavailable`.
- A host that composed no builtin registrar leaves `run_agent_name` behaviour
  unchanged; nothing is ensured on a named run.
- The engine not serving the library read refuses `UNAVAILABLE` through the
  existing operation path; the host never fabricates an entry.
- A malformed catalog (duplicate id, bad tier, missing prompt document) raises
  `CatalogError` at import; the host fails closed and serves nothing.
- A tier filter outside 1-3 is refused `INVALID_ARGUMENT` by the params model;
  the handler queries nothing.

## Requirements

- **FR-001**: The catalog module loads and validates 21 agent definitions (5 tier-1 core, 16 tier-2 domain) and 20 tier-3 forge template seeds from package data at import; malformed data fails closed. Rows: `ARBORA-BUILTIN-R001`.
- **FR-002**: The registrar ensures one `AgentLibrary` entry per catalog agent per tenant through the served library operations; it is idempotent and never rewrites an existing entry. Rows: `ARBORA-BUILTIN-R002`.
- **FR-003**: The server composition binds the registrar as a host service, and a run naming a catalog agent ensures its entry before the attestation gate; a named unknown agent is unchanged. Rows: `ARBORA-BUILTIN-R003`.
- **FR-004**: Each catalog agent owns a prompt document served as a native MCP prompt under topic `builtin-agent`. Rows: `ARBORA-BUILTIN-R004`.
- **FR-005**: The served read `builtin.agents.list` returns the catalog and the forge templates, with an optional tier filter, under scope `agent:library-read`. Rows: `ARBORA-BUILTIN-R005`.
- **FR-006**: The home, diet and outreach agents answer from engine rules and write only on receipts. Rows: `ARBORA-BUILTIN-R090`.

- **FR-009**: The catalog holds the tier-1 agent `alert-triage` with its triggers and guardrails. Rows: `ARBORA-BUILTIN-R082`.
- **FR-007**: The agent owns a served prompt document. Rows: `ARBORA-BUILTIN-R083`.
- **FR-008**: The agent hands deep work to two other built-in agents and holds no write tool. Rows: `ARBORA-BUILTIN-R084`.

## Success Criteria

- **SC-001**: Importing `arbora.builtin_agents` validates the full catalog: unique ids, tiers in 1-3, a prompt document per agent, provenance per template. Rows: `ARBORA-BUILTIN-R001`.
- **SC-002**: The first ensured run creates exactly one publish per agent; a repeat changes nothing; an operator entry survives untouched. Rows: `ARBORA-BUILTIN-R002`.
- **SC-003**: A named built-in run reaches the attestation gate with its entry present; an unknown name reaches it with no catalog write. Rows: `ARBORA-BUILTIN-R003`.
- **SC-004**: `prompts/list` serves all 21 builtin prompts with the `builtin-agent` topic count; the installed-content test passes. Rows: `ARBORA-BUILTIN-R004`.
- **SC-005**: The registry serves `builtin.agents.list`; the handler returns 21 agents and 20 templates; a tier filter narrows the result. Rows: `ARBORA-BUILTIN-R005`.
- **SC-006**: One served test proves a receipt for every write of the three agents. Rows: `ARBORA-BUILTIN-R090.9`.

## Assumptions

- The engine `AgentLibraryEntryDraft` schema accepts the builtin entries with the
  same field shape the default fleet agent already uses; role and purpose are
  free strings there.
- Connector requirements are capability classes; binding a class to a concrete
  connector namespace is deployment-time fleet discovery, not catalog data.

## Why a new spec

Searched `specs/` with the capability terms: `host-composition-boundary` owns the
default fleet agent registration (`ARBORA-HOST-R008.1001`) and the host module
census; `hosted-api-operations` owns the agent-library, prompt-library and
assistant-profile operations (`ARBORA-OPS-R912`, `ARBORA-OPS-R897.6`);
`fleet-catalog-and-tools` owns content serving (`ARBORA-FLEET-R044`) and the tool
catalog; `adaptive-capacity` owns capacity control. None owns a catalog of
built-in agent definitions, their per-tenant registration, their prompt documents,
or their discovery read. This spec owns that capability and changes nothing the
rows above own.

## Scope and interfaces

Owned behaviour: the catalog data and its import-time validation; the per-tenant
registrar; the additive ensure-on-name branch in `run_agent_name`; the 21 served
prompt documents; the served read `builtin.agents.list`.

Public contracts: the `builtin.agents.list` operation (read, scope
`agent:library-read`); the MCP prompts `builtin-<agent_id>`; `AgentLibrary`
entries with `agent_id` equal to a catalog id, role `builtin-agent`, purpose
`builtin.catalog`.

Non-goals: no run-loop change (meristem owns the run loop); no engine schema
change (medulla owns the engine); no connector implementations; no automatic
scheduling of routines; no agent auto-generation outside the forge agent's own
served writes.

## Traceability

| Label | Rows | Design section | Test ID | Evidence |
|---|---|---|---|---|
| FR-001 | `ARBORA-BUILTIN-R001` | Phase 1 | T-001, T-002, T-003 | |
| FR-002 | `ARBORA-BUILTIN-R002` | Phase 1 | T-004, T-005 | |
| FR-003 | `ARBORA-BUILTIN-R003` | Phase 1 | T-006, T-007 | |
| FR-004 | `ARBORA-BUILTIN-R004` | Phase 1 | T-008 | |
| FR-005 | `ARBORA-BUILTIN-R005` | Phase 1 | T-009, T-010 | |
| FR-009 | `ARBORA-BUILTIN-R082` | Phase 1 | T-012, T-013 | |
| FR-007 | `ARBORA-BUILTIN-R083` | Phase 1 | T-014, T-015 | |
| FR-008 | `ARBORA-BUILTIN-R084` | Phase 1 | T-015, T-016, T-017 | |
