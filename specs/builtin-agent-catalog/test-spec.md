# ARBORA-BUILTIN — Test specification

Governing spec: [spec.md](spec.md).

| Test ID | Requirement | Level | Setup and input | Expected observation | Evidence |
|---|---|---|---|---|---|
| T-001 | `ARBORA-BUILTIN-R001`, FR-001 | Unit | Import `arbora.builtin_agents` from the source tree | The catalog loads: 17 agents (5 tier-1, 12 tier-2), 20 templates, unique ids, valid tiers | |
| T-002 | `ARBORA-BUILTIN-R001`, FR-001 | Unit | Feed the validator a duplicate agent id and a bad tier | `CatalogError` names the offending record; the host fails closed | |
| T-003 | `ARBORA-BUILTIN-R001`, FR-001, `ARBORA-BUILTIN-R004`, FR-004 | Unit | Walk the catalog against `arbora/prompts/` | Every agent owns `builtin-<agent_id>.json`; every template names a source bot with rank and installs | |
| T-004 | `ARBORA-BUILTIN-R002`, FR-002 | Unit | `BuiltinAgentRegistrar.ensure` over the `FakeLibrary` double | Every agent is published once; a repeat returns `unchanged` with one publish total | |
| T-005 | `ARBORA-BUILTIN-R002`, FR-002 | Unit | Pre-seed the double with an operator entry; `ensure(context, "fleet-ops")` | The operator entry survives byte-identical; only the named agent is touched | |
| T-006 | `ARBORA-BUILTIN-R003`, FR-003 | Unit | `run_agent_name` with a `builtin_agents` service and message metadata `agent_name: fleet-ops` | The named catalog agent is ensured before the gate; the name is returned unchanged | |
| T-007 | `ARBORA-BUILTIN-R003`, FR-003 | Unit | `run_agent_name` with an unknown name, and with no service | No catalog write occurs; the default branch behaviour is unchanged | |
| T-008 | `ARBORA-BUILTIN-R004`, FR-004 | Integration | `tests/test_installed_content.py` over the installed package | `prompts/list` serves 17 `builtin-*` prompts under topic `builtin-agent`; the group count matches | |
| T-009 | `ARBORA-BUILTIN-R005`, FR-005 | Served registry | `get_registry()` and the invoke pipeline | `builtin.agents.list` is declared under scope `agent:library-read`; an unscoped caller is refused before the handler | |
| T-010 | `ARBORA-BUILTIN-R005`, FR-005 | Unit | The handler with no params and with `tier: 1`, `tier: 4` | Full catalog plus 20 templates; tier 1 narrows to the five core agents; tier 4 refuses `INVALID_ARGUMENT` | |
| T-011 | `ARBORA-BUILTIN-R010` | Unit | `tests/builtin_agents/test_domain_agents.py::test_the_new_capability_classes_load_and_unknown_ones_are_still_refused` | The five classes load; an unknown class raises `CatalogError` | |
| T-012 | `ARBORA-BUILTIN-R011` | Unit | `tests/builtin_agents/test_domain_agents.py::test_the_incident_investigator_reads_first_and_proposes_playbooks` | The record, the directive sections, the stated boundaries and every named operation are present and served; no product name appears | |
| T-013 | `ARBORA-BUILTIN-R012` | Unit | `tests/builtin_agents/test_domain_agents.py::test_the_research_loop_cross_checks_and_stores_with_provenance` | The record, the directive sections, the stated boundaries and every named operation are present and served; no product name appears | |
| T-014 | `ARBORA-BUILTIN-R013` | Unit | `tests/builtin_agents/test_domain_agents.py::test_the_market_strategist_proposes_and_never_places_orders` | The record, the directive sections, the stated boundaries and every named operation are present and served; no product name appears | |
| T-015 | `ARBORA-BUILTIN-R014` | Unit | `tests/builtin_agents/test_domain_agents.py::test_the_evolution_steward_proposes_and_never_approves` | The record, the directive sections, the stated boundaries and every named operation are present and served; no product name appears | |
| T-016 | `ARBORA-BUILTIN-R015` | Unit | `tests/builtin_agents/test_domain_agents.py::test_the_access_steward_proposes_and_never_prints_a_credential` | The record, the directive sections, the stated boundaries and every named operation are present and served; no product name appears | |
| T-017 | `ARBORA-BUILTIN-R016` | Unit | `tests/builtin_agents/test_domain_agents.py::test_the_code_cartographer_reads_code_and_never_writes_it` | The record, the directive sections, the stated boundaries and every named operation are present and served; no product name appears | |
| T-018 | `ARBORA-BUILTIN-R017` | Unit | `tests/builtin_agents/test_offering.py::test_an_agent_with_a_capability_nobody_provides_is_not_offered_and_says_which` | An agent is offered exactly when every class has an admitted provider; a missing class is named | |

## Failure modes

One table line per requirement row. A cell is `n/a: <reason>` or names the row
that owns the behaviour (`ARBORA-BUILTIN-R001` to `ARBORA-BUILTIN-R005` and `ARBORA-BUILTIN-R010` to `ARBORA-BUILTIN-R017`).

| Row | Invalid input | Missing dependency | Concurrency or race | Partial failure | Retry and idempotency | Timeout or limit | Authz boundary | Upgrade, migration, rollback |
|---|---|---|---|---|---|---|---|---|
| `ARBORA-BUILTIN-R001` | Malformed catalog data raises `CatalogError` naming the record and fails the host closed at load (`ARBORA-BUILTIN-R001`, T-002). | n/a: the catalog imports only stdlib and package data; no engine dependency at load. | n/a: `load_catalog` freezes an immutable tuple; reads are lock-free. | n/a: validation is all-or-nothing; one bad record refuses the whole load (`ARBORA-BUILTIN-R001`). | n/a: loading is pure; a repeat load returns the same frozen data. | n/a: 17 small JSON records parse in milliseconds at import. | n/a: the catalog is public package data; only the served read is access-controlled (`ARBORA-BUILTIN-R005`). | n/a: `catalog.json` replaces no prior data; rollback reverts code only. |
| `ARBORA-BUILTIN-R002` | An id outside the catalog is a no-op returning `unchanged` with zero engine calls (`ARBORA-BUILTIN-R002`, T-005). | A `current_entry` refusal other than `NOT_FOUND` propagates from the registrar unchanged (`ARBORA-BUILTIN-R002`, T-004). | Two ensures race on one agent; the loser sees the entry and returns `unchanged`, so one publish total holds (`ARBORA-BUILTIN-R002`, T-004). | Entries are created one agent at a time; a refusal stops the run before the attestation gate reads a missing entry (`ARBORA-BUILTIN-R003`). | `ensure` is idempotent; a repeat returns `unchanged` with no second publish (`ARBORA-BUILTIN-R002`, T-004). | n/a: the registrar adds no timeout of its own; the library client keeps its default. | Entries are created in the caller's tenant through the caller's served operations (`ARBORA-BUILTIN-R002`). | An operator entry is never rewritten; rollback leaves catalog entries in place and unused (`ARBORA-BUILTIN-R002`, T-005). |
| `ARBORA-BUILTIN-R003` | An unknown agent name leaves the gate byte-identical to the prior behaviour (`ARBORA-BUILTIN-R003`, T-007). | A host without the `builtin_agents` binding ensures nothing and serves the old path (`ARBORA-BUILTIN-R003`, T-007). | n/a: the branch runs inside one run before the attestation read; it shares no state. | A registrar refusal propagates before the attestation gate, so the run fails loudly instead of running unensured (`ARBORA-BUILTIN-R003`). | A retried run re-ensures to `unchanged`; the gate result is identical (`ARBORA-BUILTIN-R003`, T-006). | n/a: ensure adds at most one library round trip per run; the gate timeouts are unchanged. | n/a: the branch changes no admission decision; attestation still refuses an unattested entry (`ARBORA-BUILTIN-R003`). | The branch is additive behind a duck-typed lookup; reverting the binding restores prior behaviour exactly (`ARBORA-BUILTIN-R003`, T-007). |
| `ARBORA-BUILTIN-R004` | A document missing `instructions.core_directive` fails the installed-content validation (`ARBORA-BUILTIN-R004`, T-008). | n/a: the documents are static data; the content registration serves them with no engine dependency. | n/a: read-only package data served per request. | n/a: a malformed document fails the test suite and the wheel boot gate, never a live serve path. | n/a: serving is stateless. | n/a: 17 documents add a negligible prompt-list payload (`ARBORA-BUILTIN-R004`). | Prompt visibility follows the existing content publication rules unchanged (`ARBORA-BUILTIN-R004`). | The documents are additive files; rollback removes them and the topic count returns to the prior group (`ARBORA-BUILTIN-R004`, T-008). |
| `ARBORA-BUILTIN-R005` | A tier outside 1-3 refuses `INVALID_ARGUMENT` naming the field before the handler runs (`ARBORA-BUILTIN-R005`, T-010). | n/a: the handler queries the engine for nothing; the catalog is always available. | n/a: the read is stateless over frozen data. | n/a: one response is either the full catalog or one tier slice; no partial state exists. | n/a: repeated reads return the same catalog (`ARBORA-BUILTIN-R005`). | n/a: no I/O beyond the in-process catalog; the op pipeline timeout is unchanged. | The read is scope-gated by `agent:library-read`; an unscoped caller is refused before the handler (`ARBORA-BUILTIN-R005`, T-009). | The op is additive in the curated registry; reverting the import removes it from the served graph (`ARBORA-BUILTIN-R005`, T-009). |
| `ARBORA-BUILTIN-R006` | `ARBORA-BUILTIN-R001` (the catalog validation refuses a malformed infrastructure-agent entry) | `ARBORA-BUILTIN-R002` (the registrar ensures the agent as a graph record) | n/a: the catalog is immutable data per cut | `ARBORA-BUILTIN-R003` (the composition gate ensures the catalog as a whole) | n/a: a repeat ensure is idempotent graph data | n/a: no new limit; catalog ensure is startup work | n/a: the agent's served surface follows the built-in catalog rules | `ARBORA-BUILTIN-R001` (the catalog cut carries the new agent; pinned runs keep the pinned catalog) |
| `ARBORA-BUILTIN-R007` | `ARBORA-BUILTIN-R001` (only catalog agents can be training subjects) | `ARBORA-BUILTIN-R006` (the infrastructure agent is the first trained subject) | n/a: the optimisation job runs as one scheduled job per program | n/a: a failed run lands no revision; the prompt document changes whole | n/a: the revision lands through the catalog cut once per accepted run | n/a: the job carries the engine's own budget; no new arbora limit | n/a: the revision lands through the normal catalog cut; no new door | `ARBORA-BUILTIN-R004` (the revision lands as the served prompt document) |
| `ARBORA-BUILTIN-R008` | `ARBORA-BUILTIN-R001` (catalog validation refuses a malformed entry) | n/a: the prompts list only when both connectors are admitted, a rule of the fleet spec | n/a: a plan run is one agent run | n/a: a refused change leaves the connector as it was; no half-written plan | n/a: a repeated weekly pass proposes against the same logged results | n/a: no new limit | n/a: every change needs the person's receipt, a rule of the operations spec | n/a: the catalog entry is data |
| `ARBORA-BUILTIN-R010` | An unknown class raises `CatalogError` naming it (`ARBORA-BUILTIN-R010`). | n/a: static package data | n/a: read-only data | n/a: no state | n/a: loading is repeatable | n/a: bounded static data | n/a: the agent carries no scope; every call is authorized by its own operation | n/a: removing the record and document restores the prior catalog |
| `ARBORA-BUILTIN-R011` | A directive that names an unserved operation fails the test (`ARBORA-BUILTIN-R011`). | n/a: static package data | n/a: read-only data | n/a: no state | n/a: loading is repeatable | n/a: bounded static data | n/a: the agent carries no scope; every call is authorized by its own operation | n/a: removing the record and document restores the prior catalog |
| `ARBORA-BUILTIN-R012` | A directive that names an unserved operation fails the test (`ARBORA-BUILTIN-R011`). | n/a: static package data | n/a: read-only data | n/a: no state | n/a: loading is repeatable | n/a: bounded static data | n/a: the agent carries no scope; every call is authorized by its own operation | n/a: removing the record and document restores the prior catalog |
| `ARBORA-BUILTIN-R013` | A directive that names an unserved operation fails the test (`ARBORA-BUILTIN-R011`). | n/a: static package data | n/a: read-only data | n/a: no state | n/a: loading is repeatable | n/a: bounded static data | n/a: the agent carries no scope; every call is authorized by its own operation | n/a: removing the record and document restores the prior catalog |
| `ARBORA-BUILTIN-R014` | A directive that names an unserved operation fails the test (`ARBORA-BUILTIN-R011`). | n/a: static package data | n/a: read-only data | n/a: no state | n/a: loading is repeatable | n/a: bounded static data | n/a: the agent carries no scope; every call is authorized by its own operation | n/a: removing the record and document restores the prior catalog |
| `ARBORA-BUILTIN-R015` | A directive that names an unserved operation fails the test (`ARBORA-BUILTIN-R011`). | n/a: static package data | n/a: read-only data | n/a: no state | n/a: loading is repeatable | n/a: bounded static data | n/a: the agent carries no scope; every call is authorized by its own operation | n/a: removing the record and document restores the prior catalog |
| `ARBORA-BUILTIN-R016` | A directive that names an unserved operation fails the test (`ARBORA-BUILTIN-R011`). | n/a: static package data | n/a: read-only data | n/a: no state | n/a: loading is repeatable | n/a: bounded static data | n/a: the agent carries no scope; every call is authorized by its own operation | n/a: removing the record and document restores the prior catalog |
| `ARBORA-BUILTIN-R017` | A fleet with no declarations offers nothing (`ARBORA-BUILTIN-R017`, T-018). | A connector that does not declare the class leaves the agent unoffered, named by class (`ARBORA-BUILTIN-R017`). | n/a: the offering is computed per read | n/a: no state | n/a: the offering is repeatable | n/a: bounded by the catalog | n/a: listing carries the existing read scope (`ARBORA-BUILTIN-R005`) | n/a: removing the field restores the earlier list |

## Negative and boundary cases

- An engine `current_entry` refusal other than `NOT_FOUND` propagates from the
  registrar unchanged (T-004 variant with a refusing double).
- A catalog missing a prompt document on disk fails import validation (T-003).
- An id outside the catalog passed to `ensure(context, agent_id)` writes nothing
  (T-005).
- A tier of 0 or 4 refuses through the params model, never reaching the handler
  body (T-010).
- A host without the `builtin_agents` binding leaves `run_agent_name` behaviour
  byte-identical to `ARBORA-HOST-R008.1001` (T-007).

## Quality and release proof

Focused commands, run from a fresh worktree of `origin/main`:

```
uv run pytest tests/builtin_agents tests/agent_host tests/test_installed_content.py -q
uvx --from pre-commit==4.6.0 pre-commit run --files $(git diff --name-only origin/main...HEAD)
uvx pre-commit run spec --all-files
```

Evidence per delivery: the PR link, the head SHA, and the pytest output of the
focused run. A source test is not served acceptance; acceptance against a
released package is recorded separately by the release gate.

## Row test entries

- `ARBORA-BUILTIN-R006`: `tests/builtin_agents/test_catalog.py::test_the_home_infra_agent_is_a_catalog_entry_with_a_served_prompt` (the catalog lists the infrastructure agent and the registrar ensures it as a graph record with its prompt document)
- `ARBORA-BUILTIN-R007`: `tests/evals/test_builtin_training_loop.py::test_a_training_run_lands_the_prompt_revision_through_the_loop` (planned; a training run lands the prompt revision through the optimisation job and the catalog cut with the eval scores recorded)
- `ARBORA-BUILTIN-R008`: `tests/builtin_agents/test_catalog.py::test_the_fitness_coach_is_a_catalog_entry_with_a_served_prompt` and `tests/test_usecase_prompts.py::test_two_plans_are_created_adjusted_weekly_and_confirmed_per_change` (planned; both plans are created, adjusted weekly from logged results, and each change is confirmed)
