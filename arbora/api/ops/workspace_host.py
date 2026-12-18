"""The workspace host port and its fleet client (ARBORA-OPS-R946.1).

Arbora reaches the host only through the fleet call path (``contracts/workspace-host.md``):
each ``workspace.*`` operation maps to the connector tool of the same name with dots turned
into underscores. The call context carries the verified principal and tenant; the tenant is
never a request field. ``WorkspaceHost`` is the port the handlers use. A test binds a fake
as ``services['workspace_host']``; the real client is :class:`FleetWorkspaceHost`.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any, Protocol

from arbora.api.errors import ArboraErrorCode, FleetRefusal
from arbora.api.invoke.pipeline import OperationRefused
from arbora.core.environment import read_env

HOST_SERVER_DEFAULT = "glebe-connector"
VCS_SETTING = "workspace.vcs_server"


class WorkspaceHost(Protocol):
    """One host answering closed records, or refusing with a registry code."""

    async def call(self, tool: str, arguments: Mapping[str, Any]) -> Mapping[str, Any]:
        """A tool of the workspace host."""
        ...

    async def call_manager(
        self, tool: str, arguments: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        """A tool of the repository manager (``RM-GOVERNANCE-R040.2``)."""
        ...


def tool_name(op_id: str) -> str:
    """``workspace.files.list`` -> ``workspace_files_list``."""
    return op_id.replace(".", "_")


def tool_value(raw: Any) -> Mapping[str, Any]:
    """The closed record a tool call answered, from its structured or its text content."""
    if isinstance(raw, Mapping):
        for key in ("structuredContent", "structured_content", "value"):
            inner = raw.get(key)
            if isinstance(inner, Mapping):
                return inner
        for block in raw.get("content") or ():
            text = block.get("text") if isinstance(block, Mapping) else None
            if isinstance(text, str):
                try:
                    loaded = json.loads(text)
                except ValueError:
                    continue
                if isinstance(loaded, Mapping):
                    return loaded
        if "schema_version" in raw:
            return raw
    raise OperationRefused("RECORD_INVALID")


def _passed_code(code: str) -> str | None:
    """A host refusal that is a code of the shared registry passes through unchanged."""
    try:
        return ArboraErrorCode(code).value
    except ValueError:
        return None


class FleetWorkspaceHost:
    """The real client: ``FleetCaller`` under the verified caller of the request."""

    def __init__(self, context: Any) -> None:
        self._context = context

    async def _call(self, server: str, tool: str, arguments: Mapping[str, Any]) -> Any:
        from arbora.api.ops._common import FleetCaller

        try:
            raw = await FleetCaller(self._context).call(server, tool, dict(arguments))
        except FleetRefusal as refusal:
            if refusal.code == "UNKNOWN_TOOL":
                raise OperationRefused("HOST_CONTRACT_UNSUPPORTED") from None
            passed = _passed_code(refusal.code)
            if passed is None:
                raise
            raise OperationRefused(passed) from None
        except (ConnectionError, TimeoutError, OSError):
            raise OperationRefused("WORKSPACE_LOCATION_UNREACHABLE") from None
        return tool_value(raw)

    async def call(self, tool: str, arguments: Mapping[str, Any]) -> Mapping[str, Any]:
        server = str(read_env("ARBORA_WORKSPACE_HOST_SERVER") or HOST_SERVER_DEFAULT)
        return await self._call(server, tool, arguments)

    async def call_manager(
        self, tool: str, arguments: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        server = str(read_env("ARBORA_WORKSPACE_VCS_SERVER") or "").strip()
        if not server:
            raise OperationRefused("CONFIGURATION_MISSING", {"setting": VCS_SETTING})
        return await self._call(server, tool, arguments)


def workspace_host(context: Any) -> WorkspaceHost:
    """The host bound for this request, or the fleet client."""
    bound = context.services.get("workspace_host")
    return bound if bound is not None else FleetWorkspaceHost(context)
