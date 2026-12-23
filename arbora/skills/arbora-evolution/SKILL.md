---
name: arbora-evolution
skill_type: skill
description: >-
  Research-driven development and code-health pipeline that evolves
  meristem (and, by the same mechanism, any sibling agent-packages
  codebase) from evidence to a reviewed proposal and measured improvement.
  Orchestrates topic detection over the Knowledge Graph, research-scanner,
  graph-ingestion-and-integration, comparative-analysis, and an SDD
  implementer into one pipeline, with constitution-mandated artifact
  requirements baked into every generated plan. Also runs an AST-based
  wiring sweep for concept traceability, dead-code detection, and import
  graph analysis. For a concrete approved repository change or diff review,
  hand off to meristem-development. Triggers on "evolve
  meristem", "run evolution pipeline", "find and implement research",
  "research-driven development", "auto-evolve", "evolution scan", "wiring
  sweep", "concept audit", "dead code analysis", "traceability check", "code
  health".
---

# Arbora evolution

Turn new evidence or runtime failures into a bounded proposal, validate it
against the existing system, and promote only improvements that pass review
and regression gates. Combines research discovery with code-health analysis
tailored to meristem's 5-pillar, KG-driven architecture (ORCH, KG, AHE,
ECO, OS).

Keep evidence triage, proposal, and evaluation ownership here; hand concrete
approved implementation and diff review to `meristem-development`.

## Overview

This skill orchestrates **7 capabilities** into one evolution pipeline:

### Research pipeline

1. **Topic detection** — query the KG for hot topics, unresolved concepts, and
   high-scoring unimplemented research findings.
2. **Research scanner** — find new papers matching those topics via the
   `scholarx` connector.
3. **Knowledge Graph ingest** — ingest discovered papers and codebases into
   the KG.
4. **Comparative analysis** — analyze ingested items against the target
   codebase (default: meristem) for gaps and feature extraction.
5. **SDD plan generation** — create implementation plans with
   constitution-mandated artifacts.

### Code-health pipeline (adapted from `code-enhancer`)

6. **Wiring sweep** — AST-based import graph, dead-code, and concept
   traceability analysis (see the `arbora-wiring-sweep` console script,
   packaged at `arbora/evolution/wiring_sweep.py`).
7. **Architecture review** — C4 compliance, pillar concept coverage, and
   hot-path integration audit tailored to the 5-pillar architecture.

### Code-enhancer domains (meristem-specific)

The following analysis domains from the `code-enhancer` skill are natively
integrated, tailored to meristem's 5-pillar architecture:

| Domain | What it checks | meristem specialization |
|--------|---------------|-------------------------------|
| **Concept traceability** | 1:1:1 Code→Tests→Docs coverage for all `CONCEPT:X-Y.Z` tags | Validates against `docs/concept_map.md`; checks pillar doc pages |
| **Architecture review** | C4 component compliance, SOLID principles, deep modules | Validates all 5 pillars have matching C4 diagrams in `architecture_c4.md`; checks mixin MRO integrity |
| **Dependency audit** | `pyproject.toml` deps, version currency | Checks `pydantic-ai`, `pydantic-graph`, `kuzu`, `mcp` version alignment |
| **Test coverage** | Concept-tagged pytest coverage, FIRST rubric | Validates every concept has at least 1 tagged test; checks async test patterns |
| **Engineering heuristics** | Deep module analysis, duplication, naming | Checks for mixin anti-patterns, proper `properties=dict(...)` API usage, consistent logging |
| **Security analysis** | Secret exposure, guardrail coverage | Validates `OS-5.1` security concepts, checks env var exposure in MCP configs |
| **Documentation governance** | README, AGENTS.md, `/docs` completeness | Validates pillar summaries reference all registered concepts |

## Architecture

```mermaid
flowchart TD
    A[Start: User or scheduled trigger] --> B{Topics specified?}
    B -->|No| C[Query KG for hot topics]
    B -->|Yes| D[Use user topics]
    C --> E{Enough topics?}
    E -->|No| F[Ask clarifying questions]
    F --> D
    E -->|Yes| D
    D --> G[research-scanner: find papers]
    G --> H[ingest.submissions.create: ingest papers]
    H --> I[comparative-analysis: analyze vs target codebase]
    I --> J[Generate SDD plan items]
    J --> K[Mark topics in KG with SDD plan id]
    K --> L[Constitution artifact mandate check]
    L --> M{Auto-execute SDD?}
    M -->|No| N[Present plan for review]
    M -->|Yes| O[Execute SDD implementer]
```

Use the skill directly to run one bounded stage (a single topic-detection
sweep, one wiring-sweep report, or one proposal). Delegate the full
research-to-implementation pipeline or a scheduled cadence, keeping each
stage's KG writes behind the same review boundary. Use an economy model for
topic detection, relevance scoring, deterministic extraction, and report
generation; escalate to a stronger model for comparative analysis, SDD plan
generation, architecture review, and final synthesis — anywhere evidence
quality directly drives what gets implemented.

## How the steps reach arbora

Every step goes through the six tools `find`, `ask`, `why`, `write`, `act` and
`manage`; `using-arbora` teaches the call shape. This skill names operations by id.
Read the parameters of one with `find(op="<operation id>")` before the first call,
and use the tool its `verb` names.

| Need | Operation |
|---|---|
| State of the evolution loop, its backlog and stage | `evolution.loops.status` |
| Start or pause a pass | `evolution.loops.run`, `evolution.loops.pause` |
| Planned passes | `evolution.schedules.list` |
| Proposals: read, decide, measure | `evolution.proposals.list`, `evolution.proposals.decide`, `evolution.proposals.metrics` |
| File a gap or a defect | `defect.file`, `defect.transition` |
| Search topics, papers and code | `retrieval.search`, `query.uql`, `code.context.read` |
| Ingest a paper or a repository | `ingest.submissions.create`, `ingest.repositories.index`, `ingest.jobs.status` |
| Read requirements and plans | `spec.query`, `sdd.documents.read` |
| Mine rules and anomalies | `eg.compute.MineAssociate`, `eg.compute.MineAnomaly` |
| Optimize a prompt, a tool description or a skill | `program.optimize` |
| Run a confined program over a long context | `rlm.run` |

A pass finds gaps and proposes; it never writes code and never merges. A person or
an approved run decides with `evolution.proposals.decide`.

## Workflow

### Step 1 — Topic detection (graph first)

Read the open backlog with `evolution.loops.status` and `evolution.proposals.list`.
Then list the concepts with `query.uql` and take away those that already have an
`ADDRESSED_BY` relation. Ask two questions and subtract; one query with a negation
is not supported.

**Fallback topic sources** (if no unresolved concepts found):

1. Extract from `Concept` nodes with pillar tags (ORCH, KG, AHE, ECO, OS).
2. Mine from recent comparative-analysis gaps via `retrieval.search`.
3. Check `RELEVANCE_SCORED` edges for high-scoring unimplemented papers.

If fewer than 3 topics are found from any source, ask clarifying questions:

| Question | Default | When to ask |
|----------|---------|--------------|
| Target research areas | KG-derived topics | Always if no topics found |
| arxiv categories to scan | cs.AI, cs.MA, cs.CL, cs.SE | If user doesn't specify |
| Papers per scan | All RSS feed available | If user wants to cap it |
| Target codebase | meristem | If user doesn't specify |
| Auto-execute SDD? | No (generate plan only) | Always ask before execution |

### Step 2 — Research scan

Delegate to the `research-scanner` skill:

1. Use the detected topics to build search queries.
2. Find the paper search of the `scholarx` connector with
   `find(intent="search papers")` and call it with `fleet.call` for the last 7 days.
3. Also search with the topic keywords for broader coverage.
4. Score papers using `research-scanner`'s own `dynamic_scorer.py` (a sibling
   skill in the `universal-skills` package).

### Step 3 — Download and ingest

1. Download the best papers with the `scholarx` connector's download tool
   (`fleet.call`).
2. Ingest them with `ingest.submissions.create`.
3. Follow the ingestion with `ingest.jobs.status`.

### Step 4 — Comparative analysis

Compare the ingested items with the target codebase (default: meristem):

1. Search each capability of a paper with `retrieval.search` and
   `code.context.read`; what already exists is not a gap.
2. Order the remaining ones by the number of sources that support them.
3. For the first ones, read the source and write down the feature, its evidence and
   where it would belong.

### Step 5 — SDD plan generation

Generate an SDD implementation plan incorporating:

1. All feature recommendations from comparative analysis.
2. **Constitution-mandated artifacts** (always include these):
   - `/docs` updates
   - `AGENTS.md` updates
   - `CHANGELOG.md` entries
   - `README.md` updates
   - `.specify/` sync
   - C4 architecture diagrams
   - Pytests for all new functionality
3. Cross-reference with existing SDD plans to avoid duplication.

Before finalizing, read the constitution of the repository with `spec.query` or
`sdd.documents.read`. A plan that omits one of the mandatory artifacts is **invalid**
and must be revised.

### Step 6 — Record the result

File each gap once with `defect.file`, with the evidence and the source. A plan that
belongs to a repository goes into that repository's `specs/`, not into the graph.
`evolution.loops.status` shows afterwards what the pass recorded.

### Step 7 — Validate the improvement

- Compare against the pre-change baseline.
- Include negative and edge cases.
- Verify the live invocation path, not only the optimized artifact.
- Reject a change that moves one score while violating safety, grounding,
  cost, or latency constraints.
- Record failures and corrections as inputs to a later cycle.

### Step 8 — Implement and publish

Decide each proposal with `evolution.proposals.decide` and read the effect with
`evolution.proposals.metrics`. For a prompt, skill, routing or extraction change use
`program.optimize`; keep the job and candidate references in the evidence, never a
provider address or a credential.

Implement approved changes with `meristem-development`. Keep skill,
prompt, routing, and extraction optimizations tied to a held-out evaluation
or clear regression test. Report what changed, evidence supporting it, tests
and evaluations run, uncertainty, and any blocked follow-up. Promotion,
merge, deployment, or external publication remains subject to its normal
review boundary.

## Wiring sweep — AST-based codebase analysis

A standalone AST-based analysis tool for detecting dead code, concept
traceability gaps, and import graph anomalies in meristem. It ships
as arbora's own `arbora-wiring-sweep` console script (source at
`arbora/evolution/wiring_sweep.py`, reachable from this skill but not
itself skill content, so it stays an importable module rather than a
bundled asset).

### Usage

```bash
# Full sweep with markdown report
arbora-wiring-sweep /path/to/meristem

# JSON output for CI integration
arbora-wiring-sweep /path/to/meristem --json

# Write report to file
arbora-wiring-sweep /path/to/meristem --output report.md
```

`root` must be a meristem checkout: the tool always scans
`<root>/meristem/` and `<root>/docs/concept_map.md`.

### What it analyzes

| Analysis | Description |
|----------|--------------|
| **Import graph** | Builds module-to-module dependency edges from all `import` / `from ... import` statements |
| **Orphan modules** | Finds `.py` files never imported by any non-test, non-init module |
| **Concept traceability** | Cross-references `CONCEPT:X-Y.Z` tags across code → tests → docs |
| **Dead definitions** | Functions/classes defined but never referenced in any other file |
| **Health score** | 0-100 composite score (40pt concept coverage + 25pt orphans + 25pt dead code + 10pt syntax) |

### Health score grading

| Score | Grade | Meaning |
|-------|-------|---------|
| 80-100 | Green | Healthy — all concepts wired, minimal dead code |
| 60-79 | Yellow | Needs attention — some gaps in traceability or orphaned modules |
| 0-59 | Red | Critical — significant wiring gaps or dead code |

### CI integration

The script exits with code 1 if the health score is below 60, making it
suitable for use as a pre-commit check or CI gate in meristem:

```yaml
# .config/pre-commit.yaml
- repo: local
  hooks:
    - id: wiring-sweep
      name: Wiring Sweep
      entry: arbora-wiring-sweep . --json
      language: system
      pass_filenames: false
```

### Triggers

When the user says any of:

- "wiring sweep", "run wiring sweep"
- "concept audit", "concept traceability check"
- "dead code analysis", "find dead code"
- "traceability check"
- "code health", "check code health"

Execute the sweep, then present the markdown report to the user and
highlight:

1. Any concepts with `missing_tests` or `missing_docs`.
2. Orphan modules with high line counts (likely unmigrated code).
3. Dead definitions that may need cleanup.

## Ecosystem standardization

The evolution pipeline also governs cross-project standardization across the
agent-packages ecosystem, keeping each agent's structure, documentation, and
concept traceability consistent.

### CONCEPT ID bridge strategy

All agent-packages projects connect to meristem via
`CONCEPT:MERISTEM-ECO.messaging.native-backend-abstraction` (Unified Toolkit
Ingestion). Each project has:

- A unique CONCEPT prefix (e.g. `PORT-` for portainer-agent, `SNOW-` for
  servicenow-api).
- A `docs/concepts.md` registry mapping local concepts to cross-project
  references.
- Tool descriptions annotated with CONCEPT IDs for KG ingestion.

**Prefix registry** (public project examples; verify uniqueness during the audit):

| Prefix | Project | | Prefix | Project |
|--------|---------|---|--------|--------|
| `ABOX` | archivebox-api | | `ARR` | arr-mcp |
| `ATL` | atlassian-agent | | `AU` | meristem |
| `CMGR` | container-manager-mcp | | `DSCI` | data-science-mcp |
| `DOCDB` | documentdb-mcp | | | |
| `GH` | github-agent | | `GL` | gitlab-api |
| `HASS` | home-assistant-agent | | `JELLYFIN` | jellyfin-mcp |
| `LF` | langfuse-agent | | `LIX` | leanix-agent |
| `LM` | listmonk-api | | `MEAL` | mealie-mcp |
| `MDLD` | media-downloader | | `MSFT` | microsoft-agent |
| `NC` | nextcloud-agent | | `OC` | owncast-agent |
| `PA` | postiz-agent | | `PLANE` | plane-agent |
| `PORT` | portainer-agent | | `QBT` | qbittorrent-agent |
| `RM` | repository-manager | | `SNOW` | servicenow-api |
| `SRX` | searxng-mcp | | `SX` | scholarx |
| `SYS` | systems-manager | | `STIRLINGPDF` | stirlingpdf-agent |
| `TUI` | agent-terminal-ui | | `TUN` | tunnel-manager |
| `UKA` | uptime-kuma-agent | | `VEC` | vector-mcp |
| `WEBUI` | overstory | | `WGER` | wger-agent |
| `ANSIBLE` | ansible-tower-mcp | | | |

### Cross-project synergy mapping

When ingesting any agent-package codebase via the KG, the following
synergies are automatically detected and mapped:

1. **ECO-4.0 → All agents**: Every agent's MCP tools are discoverable via
   unified ingestion.
2. **ORCH-1.2 → All agents**: Confidence-gated routing applies to all MCP
   tool domains.
3. **OS-5.* → All agents**: Security, scheduling, and guardrails are
   inherited from meristem.
4. **KG-2.* → All agents**: Knowledge graph concepts bridge all codebase
   ingestion.

### Standardization audit checklist

As part of each evolution cycle, verify:

- [ ] Every agent has `docs/concepts.md` with a unique prefix.
- [ ] No CONCEPT prefix collisions across the ecosystem.
- [ ] All `auth.py` use standard env var patterns (`_URL`, `_TOKEN`,
      `_SSL_VERIFY`).
- [ ] All agents have `CHANGELOG.md`.
- [ ] No `legacy_readme.md` files remain in `docs/`.
- [ ] The `mcp/` subdirectory standard is documented (existing agents
      migrated over time).

## Guardrails

- Keep autonomous discovery and proposal generation separate from approval
  and production mutation.
- Do not fabricate research coverage, evaluation scores, or implementation
  evidence.
- Bound loop depth, fan-out, cost, and recurrence.
- Do not use live secrets, private endpoints, personal data, or
  machine-specific paths in evaluation material.

## References

- [`research-scanner`](https://github.com/Knuckles-Team/universal-skills/blob/main/universal_skills/research/research-scanner/SKILL.md) — paper discovery and scoring (lives in the sibling `universal-skills` package).
- [`comparative-analysis`](https://github.com/Knuckles-Team/universal-skills/blob/main/universal_skills/research/comparative-analysis/SKILL.md) — feature extraction (lives in the sibling `universal-skills` package).
- [`graph-ingestion-and-integration`](../graph-ingestion-and-integration/SKILL.md) — bulk ingestion.
- [`sdd-implementer`](https://github.com/Knuckles-Team/universal-skills/blob/main/universal_skills/development/sdd-implementer/SKILL.md) — task execution (lives in the sibling `universal-skills` package).
