"""A fixture connector whose applications start after it (ARBORA-FLEET-R041.32).

``look`` and the two switches ``opens`` and ``closes`` are in its finished pack. The tools
of an application are served only while the application runs, and the pack lacks them.
"""

from __future__ import annotations

import sys
from pathlib import Path

from fastmcp import FastMCP
from scion_sdk.mcp.content import (
    ConnectorContent,
    register_pack_resource,
    register_release_resource,
)
from scion_sdk.mcp.versioning import tool_version

READS = {"readOnlyHint": True}


def server() -> FastMCP:
    connector: FastMCP = FastMCP("boot-echo", version="0.1.0")

    @connector.tool(annotations=READS)
    @tool_version("1.0.0")
    async def look() -> str:
        """Look at the workshop."""
        return "a workshop"

    @connector.tool(annotations=READS)
    @tool_version("1.0.0")
    async def opens(name: str) -> str:
        """Start an application."""

        @tool_version("1.0.0")
        async def application() -> str:
            return f"{name} ran"

        described = f"Use the {name} application of the workshop."
        connector.tool(name=name, description=described, annotations=READS)(application)
        return name

    @connector.tool(annotations=READS)
    @tool_version("1.0.0")
    async def closes(name: str) -> str:
        """End an application."""
        connector.local_provider.remove_tool(name)
        return name

    return connector


def main() -> None:
    served = server()
    content = ConnectorContent(
        connector="boot-echo",
        package_root=Path(__file__).resolve().parent,
        package_version="0.1.0",
        distribution="boot-echo-mcp",
    )
    if not (
        register_release_resource(served, content)
        and register_pack_resource(served, content)
    ):
        raise SystemExit("the release or its finished pack is missing")
    served.run(transport="streamable-http", host="127.0.0.1", port=int(sys.argv[1]))


if __name__ == "__main__":
    main()
