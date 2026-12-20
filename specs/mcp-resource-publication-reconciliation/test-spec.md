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

## Row test entries

- `ARBORA-MCP-RESOURCES-R001.1`: `tests/fleet/test_mcp_resource_reconciliation.py::test_valid_receipt_is_reconciled` and the unreconciled cases of the same file (missing, stale, invalid, partial-family, wrong tenant).
- `ARBORA-MCP-RESOURCES-R003.1`: `tests/fleet/test_mcp_resource_reconciliation.py::test_swap_guard_raises_typed_refusal` and `::test_swap_guard_returns_matching_receipt`.
