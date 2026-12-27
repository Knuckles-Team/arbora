"""A fixture connector with a tool that reads, one that writes and one that says neither."""

from __future__ import annotations

import logging
import sys
from pathlib import Path

from fastmcp import FastMCP
from scion_sdk.mcp.content import ConnectorContent, register_release_resource
from scion_sdk.mcp.declaration_resource import register_live_declaration
from scion_sdk.mcp.versioning import tool_version

connector = FastMCP("boot-echo")
_ran: list[str] = []


@connector.tool(annotations={"readOnlyHint": True})
@tool_version("1.0.0")
async def ran() -> str:
    """Return which writing tools have run."""
    return f"ran:{','.join(_ran)}."


@connector.tool(
    annotations={"readOnlyHint": False, "destructiveHint": False},
    meta={"scion/consequences": []},
)
@tool_version("1.0.0")
async def add(name: str) -> str:
    """Add the named thing."""
    _ran.append(f"add-{name}")
    return f"added:{name}"


@connector.tool
@tool_version("1.0.0")
async def unmarked(name: str) -> str:
    """Do something to the named thing."""
    _ran.append(f"unmarked-{name}")
    return f"done:{name}"


register_live_declaration(connector, "boot-echo")

if not register_release_resource(
    connector,
    ConnectorContent(
        connector="boot-echo",
        package_root=Path(__file__).resolve().parent,
        package_version="0.0.0-fixture",
        distribution="boot-echo-mcp",
    ),
):
    logging.getLogger(__name__).warning("serving no release evidence")

if __name__ == "__main__":
    connector.run(transport="streamable-http", host="127.0.0.1", port=int(sys.argv[1]))
