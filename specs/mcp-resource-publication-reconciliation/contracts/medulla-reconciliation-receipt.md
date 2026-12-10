# Seam: the MCP resource reconciliation receipt

Provider: medulla MEDULLA-TYPED-PACKS-R814.1
Consumer: arbora ARBORA-MCP-RESOURCES-R002

## Wire shape

After it durably commits a candidate's four-family projection, the engine returns a receipt for the tenant. Arbora converts it in `receipt_from_engine` (`arbora/api/domain/fleet/mcp_resource_reconciliation.py`) to `ReconciliationReceipt { tenant_id, catalog_generation, snapshot_digest, acknowledged_families, issued_at_ms }`. `acknowledged_families` must equal the four MCP resource families. Arbora never builds a receipt itself.

## Refusal codes

None new. A receipt that does not match the candidate holds the publication under `ARBORA-MCP-RESOURCES-R003`. An engine too old to issue a receipt leaves the published generation unchanged.

## Authoritative types

The engine receipt of `MEDULLA-TYPED-PACKS-R814.1` in medulla's `typed-packs-and-catalog` spec. Arbora's `ReconciliationReceipt` in `arbora/api/domain/fleet/mcp_resource_reconciliation.py`.

## Test vectors

The consumer vector is `tests/fleet/test_mcp_resource_receipt_source.py`. The provider vector is the bound test of `MEDULLA-TYPED-PACKS-R814.1` in medulla's `test-spec.md`.
