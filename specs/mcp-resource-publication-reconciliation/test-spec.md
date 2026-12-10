# Verification contract

Verification terms (exact-commit pass/fail, fixture vs. served-release-probe evidence, no
blocking on an unavailable external environment) follow
[ARBORA-FLEET-001](../fleet-catalog-and-tools/test-spec.md). This spec's cases cover only the
reconciliation receipt model below.

## Positive and negative cases

| Area | Positive case | Negative case and required outcome |
|---|---|---|
| Receipt model | A fully matching, fresh receipt (exact tenant, generation, digest, all four families) | Missing receipt returns `reingestion-unreconciled`/`missing` |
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
| `ARBORA-MCP-RESOURCES-R001.1` | ARBORA-MCP-RESOURCES-R001.1 (a partial-family or mismatched receipt returns invalid). | ARBORA-MCP-RESOURCES-R001.1 (a missing receipt returns missing). | n/a: the gate is a pure function of its arguments. | n/a: the gate returns a value and writes nothing. | n/a: the gate is pure and deterministic. | ARBORA-MCP-RESOURCES-R001.1 (a receipt older than the maximum age returns stale). | ARBORA-MCP-RESOURCES-R001.1 (a receipt of another tenant returns invalid). | ARBORA-MCP-RESOURCES-R002 (the receipt model has no issuer field and one constructor). |
| `ARBORA-MCP-RESOURCES-R002` | ARBORA-MCP-RESOURCES-R001.1 (a malformed engine receipt fails the gate as invalid). | ARBORA-MCP-RESOURCES-R003.2 (an engine without the receipt method refuses and names it). | n/a: the rule is a static property of the source. | n/a: the row adds no write. | n/a: a static source check. | n/a: the row adds no wait. | ARBORA-MCP-RESOURCES-R002 (arbora never fabricates a passing receipt). | n/a: the model has no stored form in arbora. |
| `ARBORA-MCP-RESOURCES-R003.1` | ARBORA-MCP-RESOURCES-R003.1 (an invalid receipt raises with reason invalid). | ARBORA-MCP-RESOURCES-R003.1 (a missing receipt raises with reason missing). | n/a: the guard is a pure function. | n/a: the guard writes nothing. | n/a: the guard is pure and deterministic. | ARBORA-MCP-RESOURCES-R003.1 (a stale receipt raises with reason stale). | ARBORA-MCP-RESOURCES-R001.1 (a receipt of another tenant is invalid). | n/a: the guard holds no state. |
| `ARBORA-MCP-RESOURCES-R003.2` | ARBORA-MCP-RESOURCES-R003.1 (an invalid receipt keeps the last-known-good generation). | ARBORA-MCP-RESOURCES-R003.2 (an engine without the receipt method leaves the read unpublished and logs it). | ARBORA-MCP-RESOURCES-R003.2 (the swap holds the cache lock, so a read never sees two generations). | ARBORA-MCP-RESOURCES-R003.2 (a refusal keeps the last-known-good generation). | ARBORA-MCP-RESOURCES-R003.2 (the next reload fetches the receipt again). | ARBORA-MCP-RESOURCES-R003.2 (the receipt age bound is 1000 to 3600000 milliseconds). | ARBORA-MCP-RESOURCES-R002 (only an engine receipt can pass). | n/a: the published generation lives in memory. |
| `ARBORA-MCP-RESOURCES-R004` | ARBORA-MCP-RESOURCES-R004 (a vocabulary change without a docs update fails the test). | n/a: the test reads two files of the repository. | n/a: a static check. | n/a: the row adds no write. | n/a: a static check is safe to repeat. | n/a: a static check has no wait. | n/a: the docs are public text with no access rule. | ARBORA-MCP-RESOURCES-R004 (a renamed status fails until both docs follow). |

## Row test entries

Each row and the test that proves it, as its Verification cell states.

- `ARBORA-MCP-RESOURCES-R001.1`: `tests/fleet/test_mcp_resource_reconciliation.py::test_valid_receipt_is_reconciled`.
- `ARBORA-MCP-RESOURCES-R002`: `tests/fleet/test_mcp_resource_receipt_source.py::test_no_arbora_module_constructs_receipt_outside_gate_module`.
- `ARBORA-MCP-RESOURCES-R003.1`: `tests/fleet/test_mcp_resource_reconciliation.py::test_swap_guard_raises_typed_refusal`.
- `ARBORA-MCP-RESOURCES-R004`: `tests/fleet/test_mcp_resource_status_docs.py::test_docs_cite_gate_unreconciled_code`.
