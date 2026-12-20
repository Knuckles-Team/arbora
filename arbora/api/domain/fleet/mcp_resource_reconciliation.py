"""Typed publication gate for the durable four-family MCP resource/template set.

ARBORA-MCP-RESOURCES-001 (R001.1): arbora does not maintain a second,
process-local durability store for MCP tools/prompts/resources/resource
templates. It only claims publication once medulla hands back a
``ReconciliationReceipt`` for the tenant that acknowledges all four families.
The engine owns the receipt's generation and digest: arbora never recomputes a
canonical form of its own to compare them against. Until that receipt exists,
is stale, or is not the tenant's complete acknowledgement, the gate returns the typed ``reingestion-unreconciled``
result documented in ``docs/status.md`` / ``docs/fleet.md`` — arbora never
claims convergence it cannot prove.

See ``specs/mcp-resource-publication-reconciliation/spec.md``; the
reconciliation receipt itself is produced on the medulla side per
``MEDULLA-REPO-INGEST-001`` (``specs/repository-index-and-ingestion`` in
medulla).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

#: The durable four-family MCP resource/template set this gate reconciles.
MCP_RESOURCE_FAMILIES: frozenset[str] = frozenset(
    {"tools", "prompts", "resources", "resource_templates"}
)

GateStatus = Literal["reconciled", "reingestion-unreconciled"]

#: Stable sub-reasons for a ``reingestion-unreconciled`` result.
UnreconciledReason = Literal["missing", "stale", "invalid"]


@dataclass(frozen=True, slots=True)
class ReconciliationReceipt:
    """The durable acknowledgement medulla hands back for one candidate.

    ``acknowledged_families`` must cover exactly ``MCP_RESOURCE_FAMILIES``; a
    receipt that only covers a subset cannot certify the whole four-family set.
    """

    tenant_id: str
    catalog_generation: int
    snapshot_digest: str
    acknowledged_families: frozenset[str]
    issued_at_ms: int


@dataclass(frozen=True, slots=True)
class PublicationGateResult:
    """The typed outcome of evaluating a candidate publication against a receipt."""

    status: GateStatus
    reason: UnreconciledReason | None = None
    receipt: ReconciliationReceipt | None = None

    @property
    def code(self) -> str:
        """The stable machine-readable status code, as published in status docs."""
        return self.status


def _reconciled(receipt: ReconciliationReceipt) -> PublicationGateResult:
    return PublicationGateResult(status="reconciled", reason=None, receipt=receipt)


def _unreconciled(
    reason: UnreconciledReason, receipt: ReconciliationReceipt | None
) -> PublicationGateResult:
    return PublicationGateResult(
        status="reingestion-unreconciled", reason=reason, receipt=receipt
    )


def gate_mcp_resource_publication(
    receipt: ReconciliationReceipt | None,
    *,
    tenant_id: str,
    now_ms: int,
    max_age_ms: int,
) -> PublicationGateResult:
    """Decide whether arbora may claim publication of a candidate generation.

    Returns a ``reconciled`` result only when a receipt exists for the exact
    tenant, carries the engine's generation and digest, acknowledges every family
    in ``MCP_RESOURCE_FAMILIES``, and is not older than ``max_age_ms``. The
    receipt's generation and digest are the engine's own fold over its catalog
    rows; they are reported, never compared with an arbora-side digest. Any other case returns the typed
    ``reingestion-unreconciled`` result with a stable ``reason`` instead of
    raising, so a caller can report it without claiming convergence.
    """
    if receipt is None:
        return _unreconciled("missing", None)

    if (
        receipt.tenant_id != tenant_id
        or receipt.catalog_generation < 0
        or not receipt.snapshot_digest
        or receipt.acknowledged_families != MCP_RESOURCE_FAMILIES
    ):
        return _unreconciled("invalid", receipt)

    age_ms = now_ms - receipt.issued_at_ms
    if age_ms < 0 or age_ms > max_age_ms:
        return _unreconciled("stale", receipt)

    return _reconciled(receipt)


class PublicationRefusedError(Exception):
    """Raised when a candidate generation may not be swapped in as published.

    Carries the typed ``PublicationGateResult`` so the caller can surface the
    stable ``reason`` instead of swallowing the refusal.
    """

    def __init__(self, result: PublicationGateResult) -> None:
        self.result = result
        super().__init__(f"{result.code}: publication refused (reason={result.reason})")


def receipt_from_engine(wire: Any) -> ReconciliationReceipt | None:
    """The one place an engine receipt becomes a ``ReconciliationReceipt``.

    ``wire`` is the engine's ``McpCatalogReconciliationReceipt`` (or ``None`` for
    a foreign or absent tenant, which answers like an absent one). Nothing here
    issues a receipt (ARBORA-MCP-RESOURCES-R002); a malformed wire value is
    refused by the gate as ``invalid`` rather than repaired.
    """
    if wire is None:
        return None
    return ReconciliationReceipt(
        tenant_id=wire.tenant_id,
        catalog_generation=wire.catalog_generation,
        snapshot_digest=str(wire.snapshot_digest),
        acknowledged_families=frozenset(wire.acknowledged_families),
        issued_at_ms=wire.issued_at_ms,
    )


def require_reconciled_for_swap(
    receipt: ReconciliationReceipt | None,
    *,
    tenant_id: str,
    now_ms: int,
    max_age_ms: int,
) -> ReconciliationReceipt:
    """Return the matching receipt, or raise ``PublicationRefusedError``.

    Wraps ``gate_mcp_resource_publication`` so the publish step cannot bypass
    the gate by ignoring a returned status.
    """
    result = gate_mcp_resource_publication(
        receipt,
        tenant_id=tenant_id,
        now_ms=now_ms,
        max_age_ms=max_age_ms,
    )
    if result.status != "reconciled" or result.receipt is None:
        raise PublicationRefusedError(result)
    return result.receipt
