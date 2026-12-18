"""The deployed agent surface reads the engine's reconciliation receipt (ARBORA-FLEET-R132)."""

from __future__ import annotations

import asyncio
import time
from typing import Any

import pytest

from arbora.api.domain.fleet.catalog_reader import (
    DeferredFleetCatalogReader,
    FleetCatalogReader,
)
from arbora.api.domain.fleet.mcp_resource_reconciliation import (
    MCP_RESOURCE_FAMILIES,
    PublicationRefusedError,
    receipt_from_engine,
)
from arbora.api.ops import policy
from arbora.api.registry import Registry
from arbora.fleet.agent_surface import deployed_surface
from tests.fleet.test_catalog_convergence import EnginePort

NOW_S = 5_000.0


class ReceiptPort(EnginePort):
    """An engine whose receipt is the 3.3.6 client's own model, validated on build."""

    digest = ""

    async def reconciliation_receipt(self) -> Any:
        from medulla.generated.connector_pack import McpCatalogReconciliationReceipt

        return receipt_from_engine(
            McpCatalogReconciliationReceipt(
                tenant_id=self.context.tenant_id,
                catalog_generation=self.revision,
                snapshot_digest=self.digest,
                acknowledged_families=sorted(MCP_RESOURCE_FAMILIES),
                issued_at_ms=int(NOW_S * 1000) - 1_000,
            )
        )


def _surface(catalog: DeferredFleetCatalogReader) -> Any:
    return deployed_surface(
        Registry(list(policy.operations())),
        clock_ms=lambda: int(NOW_S * 1000),
        catalog=catalog,
    )


@pytest.mark.spec("ARBORA-FLEET-R132")
def test_the_served_composition_reads_the_engine_receipt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(time, "time", lambda: NOW_S)
    catalog = DeferredFleetCatalogReader()
    surface = _surface(catalog)
    # Before the authority installs, the surface holds no receipt and refuses.
    with pytest.raises(PublicationRefusedError):
        asyncio.run(surface.require_reconciled())

    port = ReceiptPort(revision=5)
    reader = FleetCatalogReader(port, replica="a", clock=lambda: 100.0)
    candidate = asyncio.run(reader.read())
    assert candidate.generation is not None
    port.digest = candidate.generation.digest
    catalog.install(reader)
    asyncio.run(catalog.publish_from_engine(candidate, now_ms=int(NOW_S * 1000)))

    # The engine's receipt matches the generation the published catalog was read at.
    asyncio.run(surface.require_reconciled())
    port.revision = 6  # the engine moved on: the old receipt no longer matches
    port.digest = "0" * 64
    with pytest.raises(PublicationRefusedError) as raised:
        asyncio.run(surface.require_reconciled())
    assert raised.value.result.code == "reingestion-unreconciled"
