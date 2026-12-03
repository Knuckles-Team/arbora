"""The inventory hot path through the served pipeline (ARBORA-OPS-R959.12)."""

from __future__ import annotations

from typing import Any

import medulla.engine as machine
import pytest

from arbora.api.ops import inventory
from tests.api._served_pair import serve_both
from tests.api.test_inventory_ops import RecordingWriter
from tests.inventory._world import HOSTS_YAML, bundle
from tests.inventory.test_probes import Fleet


def _result(response: Any) -> Any:
    body = response.json()
    return body.get("result", body)


@pytest.mark.spec("ARBORA-OPS-R959.12")
@pytest.mark.asyncio
async def test_served_build_twice_from_one_snapshot_writes_identical_records(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    op = next(o for o in inventory.operations() if o.id == "inventory.build")
    writer = RecordingWriter()
    live_params = {"hosts_yaml": HOSTS_YAML, "deadline_s": 30}

    async def handler(operation: Any, arguments: Any, execution: Any) -> Any:
        execution.services["inventory_ingest"] = writer
        return await inventory.handle_inventory_build(execution, arguments, operation)

    monkeypatch.setattr(inventory._common, "FleetCaller", lambda _ctx: Fleet())
    scopes = frozenset({"ingest:write", "mcp:delegate"})
    http, mcp, _ = await serve_both(op, handler, live_params, scopes=scopes)
    assert http.status_code == 200
    live = _result(http)
    snapshot = live["snapshot"]
    assert live["mode"] == "live" and mcp is not None

    digest = str(machine.machine_hosts_digest(HOSTS_YAML))
    assert snapshot["hosts_digest"] == digest
    monkeypatch.setattr(
        inventory._common,
        "FleetCaller",
        lambda _ctx: pytest.fail("replay called the fleet"),
    )
    again, _, _ = await serve_both(
        op, handler, {"hosts_yaml": HOSTS_YAML, "replay": snapshot}, scopes=scopes
    )
    assert _result(again)["mode"] == "replay"
    assert _result(again)["records_digest"] == live["records_digest"]
    # Four writes (HTTP and MCP, live) and two (replay) carry byte-identical batches.
    assert len(set(writer.batches)) == 1 and len(writer.batches) >= 3
    assert bundle(digest).dump()["schema"] == "inventory-snapshot/v1"


@pytest.mark.spec("ARBORA-OPS-R959.12")
@pytest.mark.asyncio
async def test_served_describe_matches_the_golden_file(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tests.api._lane_double import EngineDouble, context
    from tests.api.test_inventory_ops import GOLDEN, _answer, _sparql_serves

    _sparql_serves(monkeypatch)
    op = next(o for o in inventory.operations() if o.id == "inventory.describe")
    ctx = context(EngineDouble(Sparql=_answer()), monkeypatch)

    async def handler(operation: Any, arguments: Any, execution: Any) -> Any:
        return await inventory.handle_inventory_describe(ctx, arguments, operation)

    http, mcp, _ = await serve_both(
        op, handler, {"machine": "alpha"}, scopes=frozenset({"sparql:read"}), verb="ask"
    )
    assert http.status_code == 200 and mcp is not None
    with open(GOLDEN, encoding="utf-8") as golden:
        assert _result(http)["markdown"] == golden.read()
