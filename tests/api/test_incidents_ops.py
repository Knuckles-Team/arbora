"""``incidents.list`` maps severity from the declared source (ARBORA-OPS-R977)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import ecosystem

SOURCE = {
    "server": "ticketing",
    "tool": "list_incidents",
    "severity_map": {"1": "high", "2": "medium", "3": "low"},
    "resolved_states": ["closed", "resolved"],
}
ROWS = [
    {
        "incident_id": "a",
        "subject": "svc-a",
        "state": "open",
        "urgency": "1",
        "opened_at_ms": 30,
    },
    {
        "incident_id": "b",
        "subject": None,
        "state": "closed",
        "urgency": "3",
        "opened_at_ms": 20,
    },
    {
        "incident_id": "c",
        "subject": "svc-c",
        "state": "new",
        "urgency": "2",
        "opened_at_ms": 10,
    },
    {
        "incident_id": "d",
        "subject": "svc-d",
        "state": "open",
        "urgency": "9",
        "opened_at_ms": 5,
    },
]


def _context(monkeypatch: pytest.MonkeyPatch, source: Any, rows: Any = ROWS) -> Any:
    calls: list[tuple[str, dict[str, Any]]] = []

    async def invoke_registered(
        context: Any, op_id: str, params: dict[str, Any]
    ) -> Any:
        calls.append((op_id, params))
        return {"value": {"items": rows}}

    monkeypatch.setattr(ecosystem, "invoke_registered", invoke_registered)
    services = {} if source is None else {"incident_source": source}
    context = SimpleNamespace(caller=SimpleNamespace(tenant="t"), services=services)
    context.calls = calls
    return context


async def _list(context: Any, **params: Any) -> dict[str, Any]:
    op = next(o for o in ecosystem.operations() if o.id == "incidents.list")
    answer = await ecosystem.handle_incidents_list(context, {"limit": 50, **params}, op)
    return dict(answer["value"])


@pytest.mark.spec("ARBORA-OPS-R977")
async def test_incidents_list_maps_severity_and_filters_by_state(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    context = _context(monkeypatch, SOURCE)
    page = await _list(context)
    # The record with an unmapped urgency is not served; none is invented.
    assert [(i["incident_id"], i["severity"], i["state"]) for i in page["items"]] == [
        ("a", "high", "open"),
        ("b", "low", "resolved"),
        ("c", "medium", "open"),
    ]
    assert page["items"][1]["subject"] is None
    assert page["next_cursor"] is None
    assert context.calls[0][0] == "fleet.call"
    resolved = await _list(context, state="resolved")
    assert [i["incident_id"] for i in resolved["items"]] == ["b"]
    first = await _list(context, limit=2)
    assert [i["incident_id"] for i in first["items"]] == ["a", "b"]
    second = await _list(context, limit=2, cursor=first["next_cursor"])
    assert [i["incident_id"] for i in second["items"]] == ["c"]
    assert second["next_cursor"] is None
    with pytest.raises(OperationRefused) as refused:
        await _list(_context(monkeypatch, None))
    assert refused.value.code == "UNAVAILABLE"
