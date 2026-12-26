"""The incident source behind ``incidents.list`` (ARBORA-OPS-R977).

Incidents live in a connector. The source calls the one tool the operator names with the settings
``incident_source_server`` and ``incident_source_tool`` through ``fleet.call``, as the caller, so the
fleet's scope check, effect gate and audit apply. The tool answers ``items`` and, optionally,
``next_cursor`` and the ``severity_map`` the connector declares. With no tool named the source
refuses ``UNAVAILABLE``; arbora invents no incident.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops.engine_calls import unavailable_until
from arbora.api.ops.nested_invoke import invoke_registered


class FleetIncidentSource:
    """Reads one connector tool's incident page through ``fleet.call``."""

    async def read(
        self,
        context: Any,
        *,
        state: str | None,
        cursor: str | None,
        limit: int,
    ) -> dict[str, Any]:
        from arbora.api.ops.ecosystem import _decoded, _unwrap

        config = context.services["config"]
        server = getattr(config, "incident_source_server", None)
        tool = getattr(config, "incident_source_tool", None)
        if not server or not tool:
            raise unavailable_until(
                "no incident source is configured",
                "set INCIDENT_SOURCE_SERVER and INCIDENT_SOURCE_TOOL to a connected server",
            )
        arguments = {
            key: value
            for key, value in (("state", state), ("cursor", cursor), ("limit", limit))
            if value is not None
        }
        reply = await invoke_registered(
            context,
            "fleet.call",
            {"server": server, "tool": tool, "arguments": arguments},
        )
        page = _decoded(_unwrap(reply))
        if not isinstance(page, Mapping) or not isinstance(page.get("items"), list):
            raise OperationRefused(
                "UNAVAILABLE", {"reason": "the incident source answered no items"}
            )
        return dict(page)


__all__ = ["FleetIncidentSource"]
