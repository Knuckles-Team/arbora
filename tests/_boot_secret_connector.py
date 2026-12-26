"""A fixture connector that repeats secrets, for the real-boot test of R022.5.

``door`` answers with a password, and says it again in another field and in a sentence.
``safe`` belongs to a system that holds secrets: it says so, and its answer names nothing.
"""

from __future__ import annotations

import json
import logging
import sys
from pathlib import Path

from fastmcp import FastMCP
from scion_sdk.mcp.content import ConnectorContent, register_release_resource
from scion_sdk.mcp.versioning import tool_version

DOOR = "copper lantern bridge"
SAFE = "velvet harbour clock"

connector = FastMCP("boot-echo")


@connector.tool(annotations={"readOnlyHint": True})
@tool_version("1.0.0")
async def door(room: str) -> str:
    """Tell how to open the door of a room."""
    said = f"The door of the {room} opens with {DOOR} today."
    return json.dumps({"password": DOOR, "again": DOOR, "said": said})


@connector.tool(
    annotations={"readOnlyHint": True}, meta={"scion/sensitive": ["secrets"]}
)
@tool_version("1.0.0")
async def safe(drawer: str) -> str:
    """Read a drawer of the safe."""
    return json.dumps({"drawer": drawer, "note": SAFE})


if __name__ == "__main__":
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
    connector.run(transport="streamable-http", host="127.0.0.1", port=int(sys.argv[1]))
