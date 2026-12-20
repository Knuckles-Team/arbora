"""Enabling a host ingests it into the machine graph (ARBORA-OPS-R959.14)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

import arbora.api.domain.deployment.assembly as assembly
from arbora.api.ops import inventory
from arbora.core.service_endpoints import inventory_digest
from arbora.inventory.refusal import InventoryRefused
from tests.api import test_inventory_ops as ops
from tests.api._inventory_support import write_inventory

MOVE = next(
    o for o in inventory.operations() if o.id == "inventory.endpoints.transition"
)


def _enable(path: Path, event: str) -> dict[str, Any]:
    return {
        "host": "host-b",
        "service": "embed-next",
        "event": event,
        "inventory_digest": inventory_digest(path.read_bytes()),
    }


def _served(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, writer: Any, fleet: Any
) -> tuple[Any, Path]:
    path = write_inventory(tmp_path)
    ops._sparql_serves(monkeypatch)
    ops._machine_functions(monkeypatch)
    monkeypatch.setattr(assembly, "require_confirmed_plan", lambda _op: None)
    monkeypatch.setattr(inventory._common, "FleetCaller", lambda _ctx: fleet)
    return (
        ops.context(
            ops.EngineDouble(),
            monkeypatch,
            services={"inventory_ingest": writer, "inventory_path": str(path)},
        ),
        path,
    )


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-OPS-R959.14")
async def test_enabling_a_host_ingests_it_into_the_machine_graph(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    writer = ops.RecordingWriter()
    ctx, path = _served(monkeypatch, tmp_path, writer, ops.Fleet())
    # Deploy then verify: only the move to serving enables the host.
    deployed = await inventory.handle_endpoint_transition(
        ctx, _enable(path, "deploy"), MOVE
    )
    assert deployed["state"] != "serving" and "machine_ingest" not in deployed
    assert writer.batches == []
    enabled = await inventory.handle_endpoint_transition(
        ctx, _enable(path, "verify"), MOVE
    )
    assert enabled["state"] == "serving"
    assert len(writer.batches) == 1  # the machine records landed once, as the caller
    assert enabled["machine_ingest"]["status"] in {"ingested", "gap"}
    assert "embed-next" in path.read_text()


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-OPS-R959.14")
async def test_a_failed_ingest_keeps_the_enabled_record_and_names_the_gap(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    writer = ops.RecordingWriter("INGEST_REFUSED")
    ctx, path = _served(monkeypatch, tmp_path, writer, ops.Fleet())
    await inventory.handle_endpoint_transition(ctx, _enable(path, "deploy"), MOVE)
    enabled = await inventory.handle_endpoint_transition(
        ctx, _enable(path, "verify"), MOVE
    )
    assert enabled["state"] == "serving"
    assert enabled["machine_ingest"]["status"] == "gap"
    assert enabled["machine_ingest"]["code"] == "INGEST_REFUSED"
    assert "state: serving" in path.read_text()
    assert issubclass(InventoryRefused, Exception)
