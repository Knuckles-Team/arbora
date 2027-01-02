# Verification contract

Verification terms (exact-commit pass/fail, fixture vs. served-release-probe evidence, no
blocking on an unavailable external environment) follow
[ARBORA-FLEET-001](../fleet-catalog-and-tools/test-spec.md). This spec's cases cover only the
reconciliation receipt model below.

## Positive and negative cases

| Area | Positive case | Negative case and required outcome |
|---|---|---|
| Receipt model | A fully matching, fresh receipt (exact tenant, the engine's own generation and digest, all four families) | Missing receipt returns `reingestion-unreconciled`/`missing` |
| Freshness | Receipt issued within `max_age_ms` of now | Receipt older than `max_age_ms` returns `reingestion-unreconciled`/`stale` |
| Candidate match | Receipt's tenant, `catalog_generation`, and `snapshot_digest` match the candidate exactly | Any one mismatched field returns `reingestion-unreconciled`/`invalid` |
| Family coverage | Receipt acknowledges exactly `{tools, prompts, resources, resource_templates}` | A receipt acknowledging a subset of the four families returns `reingestion-unreconciled`/`invalid` |
| Publish wiring (`ARBORA-MCP-RESOURCES-R003.2`, not built in this slice) | A `reconciled` result allows the generation swap | A `reingestion-unreconciled` result blocks the swap and the result is surfaced, not swallowed |
| Docs consistency (R004, not built in this slice) | `docs/status.md` / `docs/fleet.md` name the same status/reason vocabulary as the gate | A vocabulary change in the gate without a matching docs update fails review |

## This slice's test file

`tests/fleet/test_mcp_resource_reconciliation.py` covers: missing receipt, stale receipt, digest
mismatch, generation mismatch, partial family acknowledgement, wrong tenant (all
`reingestion-unreconciled`), and one fully matching fresh receipt (`reconciled`).

## Failure modes

| Row | Invalid input | Missing dependency | Concurrency or race | Partial failure | Retry and idempotency | Timeout or limit | Authz boundary | Upgrade, migration, rollback |
|---|---|---|---|---|---|---|---|---|
| `ARBORA-MCP-RESOURCES-R001.1` | ARBORA-MCP-RESOURCES-R001.1 (a receipt with no digest is invalid) | ARBORA-MCP-RESOURCES-R001.1 (no receipt answers missing) | n/a: the gate is a pure function | ARBORA-MCP-RESOURCES-R001.1 (a partial family acknowledgement is unreconciled) | n/a: the gate has no effect to repeat | ARBORA-MCP-RESOURCES-R001.1 (a receipt older than the bound is stale) | ARBORA-MCP-RESOURCES-R001.1 (a receipt of another tenant is unreconciled) | n/a: no state migrates |
| `ARBORA-MCP-RESOURCES-R003.1` | ARBORA-MCP-RESOURCES-R003.1 (an unreconciled result raises the typed refusal) | ARBORA-MCP-RESOURCES-R001.1 (the guard wraps the gate) | n/a: the guard is a pure function | ARBORA-MCP-RESOURCES-R003.1 (a refusal carries the typed result) | n/a: the guard has no effect to repeat | ARBORA-MCP-RESOURCES-R001.1 (the freshness bound applies) | ARBORA-MCP-RESOURCES-R001.1 (the exact tenant applies) | n/a: no state migrates |
| `ARBORA-MCP-RESOURCES-R002` | ARBORA-MCP-RESOURCES-R002 (a receipt that arbora builds locally is never treated as passing) | n/a: the gate evaluates only a receipt it is handed, so it calls no service of its own | n/a: the receipt is a frozen value, so no shared state changes it | n/a: a receipt that is not issued is never built, so no partial receipt exists | n/a: a repeated check reads the same source files and gives the same answer | n/a: the check parses source modules and waits for no limit | ARBORA-MCP-RESOURCES-R002 (the receipt has no issuer field and no second constructor in arbora) | n/a: the row fixes the receipt source and changes no stored data or version |
| `ARBORA-MCP-RESOURCES-R004` | n/a: the check reads two docs and the gate status and takes no caller input; the row and its code name no error code | n/a: the check reads the doc files and the gate status only and calls no service | n/a: the docs are read by each check and nothing writes to them during a check | n/a: a check writes nothing, so a failed read leaves no partial doc change | n/a: a repeated check reads the same docs and gives the same answer | n/a: the check reads text and waits for no limit | ARBORA-MCP-RESOURCES-R004 (the status row states no publication claim) | ARBORA-MCP-RESOURCES-R004 (the docs stay hand-written and are checked against the gate result) |
| `ARBORA-MCP-RESOURCES-R003.2` | ARBORA-MCP-RESOURCES-R003.2 (an invalid receipt makes the reload outcome invalid and keeps the last good generation) | ARBORA-MCP-RESOURCES-R003.2 (a missing receipt makes the reload outcome missing and the last good generation stays active) | n/a: the swap happens after one guard check on one candidate | ARBORA-MCP-RESOURCES-R003.2 (the last good generation stays active when the publish step does not pass) | n/a: a repeated reload checks the new receipt again and swaps only on a match | ARBORA-MCP-RESOURCES-R003.2 (a receipt is judged stale when it is older than the receipt max age setting) | ARBORA-MCP-RESOURCES-R003.2 (the receipt comes only from the engine) | n/a: the row adds a publish step and stores no data to migrate |

## Row test entries

- `ARBORA-MCP-RESOURCES-R001.1`: `tests/fleet/test_mcp_resource_reconciliation.py::test_valid_receipt_is_reconciled` and the unreconciled cases of the same file (missing, stale, invalid, partial-family, wrong tenant).
- `ARBORA-MCP-RESOURCES-R003.1`: `tests/fleet/test_mcp_resource_reconciliation.py::test_swap_guard_raises_typed_refusal` and `::test_swap_guard_returns_matching_receipt`.
- `ARBORA-MCP-RESOURCES-R002`: `tests/fleet/test_mcp_resource_receipt_source.py::test_no_arbora_module_constructs_receipt_outside_gate_module` observes that only the reconciliation module of arbora constructs a reconciliation receipt and no other module does.
- `ARBORA-MCP-RESOURCES-R004`: `tests/fleet/test_mcp_resource_status_docs.py::test_docs_cite_gate_unreconciled_code` observes that the status and fleet docs each cite the reingestion-unreconciled code in backticks.
