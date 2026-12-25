"""The incidents.list read (ARBORA-OPS-R977)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import ecosystem

MAP = {"1": "high", "2": "medium", "3": "low"}


class _Source:
    def __init__(self, rows: list[dict[str, Any]], severity_map: dict[str, str]):
        self.rows, self.severity_map = rows, severity_map
        self.asked: list[Any] = []

    async def read(self, context: Any, **query: Any) -> dict[str, Any]:
        self.asked.append(query)
        rows = [r for r in self.rows if query["state"] in (None, r["state"])]
        return {
            "items": rows,
            "next_cursor": "n",
            "severity_map": self.severity_map,
        }


def _row(incident: str, urgency: str, state: str = "open", **extra: Any) -> dict:
    return {
        "incident_id": incident,
        "subject": "arr-mcp",
        "state": state,
        "urgency": urgency,
        "opened_at_ms": 5,
        **extra,
    }


def _context(source: Any) -> Any:
    services = {} if source is None else {"incident_source": source}
    return SimpleNamespace(caller=SimpleNamespace(tenant="tenant-a"), services=services)


@pytest.mark.spec("ARBORA-OPS-R977")
@pytest.mark.asyncio
async def test_incidents_list_maps_severity_and_filters_by_state() -> None:
    op = {o.id: o for o in ecosystem.operations()}["incidents.list"]
    assert op.verb.value == "ask" and op.effect.value == "read"
    assert op.scopes == frozenset({"kg:read"})
    source = _Source(
        [
            _row("i1", "1"),
            _row("i2", "2", state="resolved", subject=None),
            _row("i3", "3"),
            _row("i4", "1", tenant="tenant-b"),
        ],
        MAP,
    )
    context = _context(source)
    everything = (await ecosystem.handle_incidents_list(context, {}, op))["value"]
    assert [(i["incident_id"], i["severity"]) for i in everything["items"]] == [
        ("i1", "high"),
        ("i2", "medium"),
        ("i3", "low"),
    ]  # another tenant's record is never shown
    assert everything["items"][1]["subject"] is None
    assert set(everything["items"][0]) == {
        "incident_id",
        "subject",
        "state",
        "severity",
        "opened_at_ms",
    }
    resolved = (
        await ecosystem.handle_incidents_list(
            context, {"state": "resolved", "limit": 7, "cursor": "c"}, op
        )
    )["value"]
    assert [i["incident_id"] for i in resolved["items"]] == ["i2"]
    assert source.asked[-1] == {"state": "resolved", "cursor": "c", "limit": 7}
    assert resolved["next_cursor"] == "n"
    with pytest.raises(OperationRefused) as unbound:
        await ecosystem.handle_incidents_list(_context(None), {}, op)
    assert unbound.value.code == "UNAVAILABLE"


@pytest.mark.spec("ARBORA-OPS-R905")
@pytest.mark.asyncio
async def test_an_urgency_without_a_declared_severity_is_unknown() -> None:
    op: Any = None  # the handler does not read it
    # An urgency the connector's declared map lacks is unknown, never guessed.
    mixed = _context(_Source([_row("i1", "1"), _row("i9", "severe")], MAP))
    shown = (await ecosystem.handle_incidents_list(mixed, {}, op))["value"]["items"]
    assert [row["severity"] for row in shown] == ["high", "unknown"]
    assert shown[1]["unknown_words"] == {"severity": "severe"}
    with pytest.raises(OperationRefused) as unmapped:
        await ecosystem.handle_incidents_list(
            _context(_Source([{**_row("i9", "9"), "urgency": None}], MAP)), {}, op
        )
    assert unmapped.value.code == "UNAVAILABLE"
