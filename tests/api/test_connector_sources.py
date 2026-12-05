"""The incident source and desired-status reader are real adapters (ARBORA-OPS-R973, R977)."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import incident_source
from arbora.mcp_server import served_invocation
from arbora.mcp_server.connector_desired import ControlPlaneDesiredStatus


def _context(**settings: Any) -> Any:
    return SimpleNamespace(
        caller=SimpleNamespace(tenant="t", principal="p"),
        services={"config": SimpleNamespace(**settings)},
    )


@pytest.mark.spec("ARBORA-OPS-R977")
@pytest.mark.asyncio
async def test_incident_source_reads_the_named_tool_through_fleet_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent: list[tuple[str, dict[str, Any]]] = []

    async def invoke(context: Any, op: str, params: dict[str, Any]) -> Any:
        sent.append((op, params))
        page = {"items": [{"incident_id": "i1"}], "severity_map": {"1": "high"}}
        return {"value": {"content": [{"type": "text", "text": json.dumps(page)}]}}

    monkeypatch.setattr(incident_source, "invoke_registered", invoke)
    source = incident_source.FleetIncidentSource()
    page = await source.read(
        _context(incident_source_server="snow", incident_source_tool="list"),
        state="open",
        cursor=None,
        limit=5,
    )
    assert page["items"] == [{"incident_id": "i1"}]
    assert sent == [
        (
            "fleet.call",
            {
                "server": "snow",
                "tool": "list",
                "arguments": {"state": "open", "limit": 5},
            },
        )
    ]
    with pytest.raises(OperationRefused) as unset:
        await source.read(
            _context(incident_source_server=None, incident_source_tool=None),
            state=None,
            cursor=None,
            limit=5,
        )
    assert unset.value.code == "UNAVAILABLE"


class _Repo:
    def __init__(self) -> None:
        self.asked: list[tuple[Any, str]] = []

    def get_desired(self, scope: Any, server_id: str) -> Any:
        self.asked.append((scope, server_id))
        if server_id == "arr":
            return SimpleNamespace(desired_status="quarantined")
        return None


@pytest.mark.spec("ARBORA-OPS-R973")
def test_desired_status_reads_the_repository_in_the_callers_scope() -> None:
    repo = _Repo()
    reader = ControlPlaneDesiredStatus(repo)
    caller = SimpleNamespace(tenant="t", principal="p")
    assert reader(caller, "arr") == "quarantined"
    assert reader(caller, "other") is None
    assert repo.asked[0][0].tenant_id == "t"
    assert ControlPlaneDesiredStatus(None)(caller, "arr") is None


@pytest.mark.spec("ARBORA-OPS-R973")
def test_the_served_composition_binds_both_sources() -> None:
    bound = served_invocation._with_connector_sources({"x": 1})
    assert bound is not None
    assert isinstance(bound["incident_source"], incident_source.FleetIncidentSource)
    assert isinstance(bound["connector_desired_status"], ControlPlaneDesiredStatus)
    assert served_invocation._with_connector_sources(None) is None


@pytest.mark.spec("ARBORA-OPS-R973")
def test_the_fleet_catalog_is_the_served_desired_status_source(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    catalog = tmp_path / "mcp_config.json"
    catalog.write_text(
        json.dumps({"mcpServers": {"arr": {"command": "x"}, "old": {"disabled": True}}})
    )
    monkeypatch.setenv("ARBORA_CONFIG_DIR", str(tmp_path))
    bound = served_invocation._with_connector_sources({})
    assert bound is not None
    reader = bound["connector_desired_status"]
    caller = SimpleNamespace(tenant="t", principal="p")
    assert reader(caller, "arr") == "enabled"
    assert reader(caller, "old") == "disabled"
    assert reader(caller, "unlisted") is None
    catalog.write_text(json.dumps({"mcpServers": {"arr": {"disabled": True}}}))
    assert reader(caller, "arr") == "disabled"  # the changed file is re-read
