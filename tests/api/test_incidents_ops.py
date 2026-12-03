"""``incidents.list`` serves the incident source a connector declares (ARBORA-OPS-R977).

The source, its tool, its record keys, the severity map and the resolved
states all come from the connector's declaration, never from the host.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from scion_sdk.manifest.model import SchemaMapping
from scion_sdk.manifest.sources import IngestSourceDeclaration, IngestSourceSpec

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import ecosystem

MAPPING = SchemaMapping(
    ontology_class="https://example.test/ontology#Incident",
    fields={
        "service": "affectsConfigurationItem",
        "state": "incidentState",
        "urgency": "priority",
    },
)


def _declaration(*, preset: Any = None, ontology_class: Any = None) -> Any:
    incident = {
        "severity_map": {"1": "high", "2": "medium", "3": "low"},
        "resolved_states": ["closed", "resolved"],
    }
    mapping = (
        MAPPING
        if ontology_class is None
        else SchemaMapping(ontology_class=ontology_class, fields=MAPPING.fields)
    )
    return IngestSourceDeclaration(
        connector="ticketing",
        sources=(
            IngestSourceSpec(
                source_id="incidents",
                record_type="Ticket",
                tools=("list_incidents",),
                id_field="sys_id",
                arguments={"limit": 100},
                records_path="result",
                preset={"incident": incident} if preset is None else preset,
            ),
        ),
        schema_mappings={"Ticket": mapping},
    )


SOURCE = {"ticketing": _declaration()}
ROWS = [
    {"sys_id": "a", "service": "svc-a", "state": "open", "urgency": "1", "opened": 30},
    {"sys_id": "b", "service": None, "state": "closed", "urgency": "3", "opened": 20},
    {"sys_id": "c", "service": "svc-c", "state": "new", "urgency": "2", "opened": 10},
    {"sys_id": "d", "service": "svc-d", "state": "open", "urgency": "9", "opened": 5},
]


class _Runner:
    def __init__(self, declarations: Any) -> None:
        self.declarations_by_server = declarations

    async def declarations(self, caller: Any) -> Any:
        return self.declarations_by_server


def _context(
    monkeypatch: pytest.MonkeyPatch, declarations: Any, rows: Any = ROWS
) -> Any:
    calls: list[tuple[str, dict[str, Any]]] = []

    async def invoke_registered(
        context: Any, op_id: str, params: dict[str, Any]
    ) -> Any:
        calls.append((op_id, params))
        return {"value": {"result": rows}}

    monkeypatch.setattr(ecosystem, "invoke_registered", invoke_registered)
    services = {} if declarations is None else {"ingest_runner": _Runner(declarations)}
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
    assert (
        page["items"][1]["subject"] is None and page["items"][0]["subject"] == "svc-a"
    )
    # No core term holds an incident's opening time yet: it is null, not guessed.
    assert {i["opened_at_ms"] for i in page["items"]} == {None}
    assert page["next_cursor"] is None
    # The call is the declared tool with the declared fixed arguments.
    assert context.calls[0] == (
        "fleet.call",
        {"server": "ticketing", "tool": "list_incidents", "arguments": {"limit": 100}},
    )
    resolved = await _list(context, state="resolved")
    assert [i["incident_id"] for i in resolved["items"]] == ["b"]
    first = await _list(context, limit=2)
    assert [i["incident_id"] for i in first["items"]] == ["a", "b"]
    second = await _list(context, limit=2, cursor=first["next_cursor"])
    assert [i["incident_id"] for i in second["items"]] == ["c"]
    assert second["next_cursor"] is None


@pytest.mark.spec("ARBORA-OPS-R977")
async def test_no_connector_declaring_an_incident_source_is_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    undeclared = (
        None,
        {},
        {
            "ticketing": _declaration(
                ontology_class="https://example.test/ontology#Ticket"
            )
        },
        {"ticketing": _declaration(preset={})},
        {
            "ticketing": _declaration(
                preset={
                    "incident": {"severity_map": {"1": "urgent"}, "resolved_states": []}
                }
            )
        },
    )
    for declarations in undeclared:
        with pytest.raises(OperationRefused) as refused:
            await _list(_context(monkeypatch, declarations))
        assert refused.value.code == "UNAVAILABLE"
