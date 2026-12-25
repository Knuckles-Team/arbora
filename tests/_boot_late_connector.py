"""A fixture connector that arbora hears of while it runs."""

from __future__ import annotations

import logging
import sys
from pathlib import Path

from fastmcp import FastMCP
from scion_sdk.mcp.content import ConnectorContent, register_release_resource
from scion_sdk.mcp.versioning import tool_version

connector = FastMCP("boot-late")


@connector.tool(annotations={"readOnlyHint": True})
@tool_version("1.0.0")
async def look(name: str) -> str:
    """Return the name."""
    return f"look:{name}"


if not register_release_resource(
    connector,
    ConnectorContent(
        connector="boot-late",
        package_root=Path(__file__).resolve().parent,
        package_version="0.0.0-fixture",
        distribution="boot-late-mcp",
    ),
):
    logging.getLogger(__name__).warning("serving no release evidence")

if __name__ == "__main__":
    connector.run(transport="streamable-http", host="127.0.0.1", port=int(sys.argv[1]))
