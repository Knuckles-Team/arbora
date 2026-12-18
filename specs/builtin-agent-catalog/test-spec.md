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
| T-011 | `ARBORA-BUILTIN-R082`, FR-006 | Unit | `tests/builtin_agents/test_catalog.py::test_alert_triage_is_a_tier_one_agent_with_governed_actions` (planned) | The test passes and asserts the outcome of the row | |
| T-012 | `ARBORA-BUILTIN-R082`, FR-006 | Unit | `tests/builtin_agents/test_catalog.py::test_every_agent_definition_owns_a_prompt_document` (planned) | The test passes and asserts the outcome of the row | |
| T-013 | `ARBORA-BUILTIN-R083`, FR-007 | Unit | `tests/test_installed_content.py::test_arbora_prompts_are_data_with_title_tags_and_meta` (planned) | The test passes and asserts the outcome of the row | |
| T-014 | `ARBORA-BUILTIN-R083`, FR-007 | Unit | `tests/builtin_agents/test_catalog.py::test_alert_triage_directive_names_the_bounds` (planned) | The test passes and asserts the outcome of the row | |
| T-015 | `ARBORA-BUILTIN-R084`, FR-008 | Unit | `tests/builtin_agents/test_alert_triage.py::test_handoff_is_a_plan_run_with_the_case_id` (planned) | The test passes and asserts the outcome of the row | |
| T-016 | `ARBORA-BUILTIN-R084`, FR-008 | Unit | `tests/builtin_agents/test_alert_triage.py::test_agent_holds_no_write_tool` (planned) | The test passes and asserts the outcome of the row | |
| T-017 | `ARBORA-BUILTIN-R084`, FR-008 | Unit | `tests/builtin_agents/test_alert_triage.py::test_home_infra_handoff_scope_is_read_only_and_needs_the_case_id` (planned) | The test passes and asserts the outcome of the row | |

## Failure modes

One table line per requirement row. A cell is `n/a: <reason>` or names the row
that owns the behaviour (`ARBORA-BUILTIN-R001` to `ARBORA-BUILTIN-R005`, `ARBORA-BUILTIN-R082` to `ARBORA-BUILTIN-R084`).

| Row | Invalid input | Missing dependency | Concurrency or race | Partial failure | Retry and idempotency | Timeout or limit | Authz boundary | Upgrade, migration, rollback |
|---|---|---|---|---|---|---|---|---|
| `ARBORA-BUILTIN-R001` | Malformed catalog data raises `CatalogError` naming the record and fails the host closed at load (`ARBORA-BUILTIN-R001`, T-002). | n/a: the catalog imports only stdlib and package data; no engine dependency at load. | n/a: `load_catalog` freezes an immutable tuple; reads are lock-free. | n/a: validation is all-or-nothing; one bad record refuses the whole load (`ARBORA-BUILTIN-R001`). | n/a: loading is pure; a repeat load returns the same frozen data. | n/a: 17 small JSON records parse in milliseconds at import. | n/a: the catalog is public package data; only the served read is access-controlled (`ARBORA-BUILTIN-R005`). | n/a: `catalog.json` replaces no prior data; rollback reverts code only. |
| `ARBORA-BUILTIN-R002` | An id outside the catalog is a no-op returning `unchanged` with zero engine calls (`ARBORA-BUILTIN-R002`, T-005). | A `current_entry` refusal other than `NOT_FOUND` propagates from the registrar unchanged (`ARBORA-BUILTIN-R002`, T-004). | Two ensures race on one agent; the loser sees the entry and returns `unchanged`, so one publish total holds (`ARBORA-BUILTIN-R002`, T-004). | Entries are created one agent at a time; a refusal stops the run before the attestation gate reads a missing entry (`ARBORA-BUILTIN-R003`). | `ensure` is idempotent; a repeat returns `unchanged` with no second publish (`ARBORA-BUILTIN-R002`, T-004). | n/a: the registrar adds no timeout of its own; the library client keeps its default. | Entries are created in the caller's tenant through the caller's served operations (`ARBORA-BUILTIN-R002`). | An operator entry is never rewritten; rollback leaves catalog entries in place and unused (`ARBORA-BUILTIN-R002`, T-005). |
| `ARBORA-BUILTIN-R003` | An unknown agent name leaves the gate byte-identical to the prior behaviour (`ARBORA-BUILTIN-R003`, T-007). | A host without the `builtin_agents` binding ensures nothing and serves the old path (`ARBORA-BUILTIN-R003`, T-007). | n/a: the branch runs inside one run before the attestation read; it shares no state. | A registrar refusal propagates before the attestation gate, so the run fails loudly instead of running unensured (`ARBORA-BUILTIN-R003`). | A retried run re-ensures to `unchanged`; the gate result is identical (`ARBORA-BUILTIN-R003`, T-006). | n/a: ensure adds at most one library round trip per run; the gate timeouts are unchanged. | n/a: the branch changes no admission decision; attestation still refuses an unattested entry (`ARBORA-BUILTIN-R003`). | The branch is additive behind a duck-typed lookup; reverting the binding restores prior behaviour exactly (`ARBORA-BUILTIN-R003`, T-007). |
| `ARBORA-BUILTIN-R004` | A document missing `instructions.core_directive` fails the installed-content validation (`ARBORA-BUILTIN-R004`, T-008). | n/a: the documents are static data; the content registration serves them with no engine dependency. | n/a: read-only package data served per request. | n/a: a malformed document fails the test suite and the wheel boot gate, never a live serve path. | n/a: serving is stateless. | n/a: 17 documents add a negligible prompt-list payload (`ARBORA-BUILTIN-R004`). | Prompt visibility follows the existing content publication rules unchanged (`ARBORA-BUILTIN-R004`). | The documents are additive files; rollback removes them and the topic count returns to the prior group (`ARBORA-BUILTIN-R004`, T-008). |
| `ARBORA-BUILTIN-R005` | A tier outside 1-3 refuses `INVALID_ARGUMENT` naming the field before the handler runs (`ARBORA-BUILTIN-R005`, T-010). | n/a: the handler queries the engine for nothing; the catalog is always available. | n/a: the read is stateless over frozen data. | n/a: one response is either the full catalog or one tier slice; no partial state exists. | n/a: repeated reads return the same catalog (`ARBORA-BUILTIN-R005`). | n/a: no I/O beyond the in-process catalog; the op pipeline timeout is unchanged. | The read is scope-gated by `agent:library-read`; an unscoped caller is refused before the handler (`ARBORA-BUILTIN-R005`, T-009). | The op is additive in the curated registry; reverting the import removes it from the served graph (`ARBORA-BUILTIN-R005`, T-009). |
| `ARBORA-BUILTIN-R082` | A duplicate id or a bad tier raises `CatalogError` (`ARBORA-BUILTIN-R001`). | n/a: the catalog is package data. | n/a: frozen tuple, lock-free reads. | n/a: all-or-nothing load (`ARBORA-BUILTIN-R001`). | n/a: loading is pure. | n/a: one small record. | n/a: public package data. | Older tenants gain the entry on the next ensure (`ARBORA-BUILTIN-R002`). |
| `ARBORA-BUILTIN-R083` | A document without `instructions.core_directive` fails content validation (`ARBORA-BUILTIN-R004`). | n/a: static data. | n/a: read-only package data. | n/a: a malformed document fails the wheel boot gate. | n/a: serving is stateless. | n/a: one document. | Prompt visibility follows the content publication rules (`ARBORA-BUILTIN-R004`). | n/a: a new document. |
| `ARBORA-BUILTIN-R084` | A handoff without a case id refuses `CASE_ID_REQUIRED` (`ARBORA-BUILTIN-R084`). | A missing receiving agent is ensured by the registrar (`ARBORA-BUILTIN-R003`). | Two handoffs for one case run as two plan runs under the case lease (`ARBORA-BUILTIN-R082`). | A failed receiving run is recorded as a gap in the case (`ARBORA-BUILTIN-R084`). | A repeated handoff returns the stored plan run (`ARBORA-BUILTIN-R082`). | The plan run holds the budget of the case (`ARBORA-BUILTIN-R082`). | The receiving agent runs with the case authority only (`ARBORA-BUILTIN-R084`). | n/a: no stored format changes. |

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
