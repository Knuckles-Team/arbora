"""The lease operations show no request that waits for approval (ARBORA-IDENTITY-R051)."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.ops import access_service, engine_calls

GRANT = {"arguments": "who gets how much", "op_id": "money.transfer"}
KINDS = ("action.approval", "arbora.plan", "arbora.human_grant", "capacity")


class Leases:
    def __init__(self) -> None:
        self.rows = [
            {"lease_id": kind, "kind": kind, "status": "active", "grant": GRANT}
            for kind in KINDS
        ]

    async def list(self, **_asked: Any) -> Any:
        return {"leases": self.rows, "next_cursor": "c"}

    async def get(self, *, tenant: str, lease_id: str) -> Any:
        return next(row for row in self.rows if row["lease_id"] == lease_id)


@pytest.mark.spec("ARBORA-IDENTITY-R051")
def test_a_reader_of_leases_sees_no_arguments_of_a_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    @asynccontextmanager
    async def process(_context: Any, _scope: str) -> Any:
        yield SimpleNamespace(control_leases=Leases())

    monkeypatch.setattr(engine_calls, "process_client", process)
    context = SimpleNamespace(caller=SimpleNamespace(tenant="tenant:one"))
    page = asyncio.run(access_service.list_leases(context, {}, None))
    shown = [row["lease_id"] for row in page["leases"] if "grant" in row]
    assert (shown, page["next_cursor"]) == (["capacity"], "c")
    assert [row["status"] for row in page["leases"]] == ["active"] * 4
    for kind in KINDS:
        row = asyncio.run(access_service.get_lease(context, {"lease_id": kind}, None))
        assert ("grant" in row) is (kind == "capacity")
