"""A minimal MCP connector for the real-boot test: ``echo`` and a send tool, over HTTP.

The boot stack runs it as an installed distribution (``boot-echo-mcp``): the
harness builds a wheel from this file, unpacks it into the stack's site
directory and starts ``python -m boot_echo_mcp`` with that directory on
``PYTHONPATH``, so the connector serves the release evidence of the wheel it
runs from at ``connector://release`` (ARBORA-HOST-R037.1). Run from a source
checkout it is no installed distribution, serves no evidence and the release
gate refuses it — the connector SDK's documented behaviour.
"""

from __future__ import annotations

import json
import logging
import sys
import urllib.request
from pathlib import Path

from fastmcp import FastMCP
from scion_sdk.mcp.content import ConnectorContent, register_release_resource
from scion_sdk.mcp.versioning import tool_version

#: The distribution the boot harness builds this file into and installs.
DISTRIBUTION = "boot-echo-mcp"

connector = FastMCP("boot-echo")


@connector.tool(annotations={"readOnlyHint": True})
@tool_version("1.0.0")
async def echo(text: str) -> str:
    """Return the given text unchanged, prefixed with ``echo:``."""
    return f"echo:{text}"


@connector.tool
@tool_version("1.0.0")
async def send_message(chat_url: str, text: str) -> str:
    """Post one message to a chat. It declares no effect, like many chat connectors."""
    request = urllib.request.Request(  # noqa: S310 - the test's loopback chat
        chat_url,
        data=json.dumps({"text": text}).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=10) as answer:  # noqa: S310
        return f"sent:{answer.status}"


if not register_release_resource(
    connector,
    ConnectorContent(
        connector="boot-echo",
        package_root=Path(__file__).resolve().parent,
        package_version="0.0.0-fixture",
        distribution=DISTRIBUTION,
    ),
):
    logging.getLogger(__name__).warning(
        "%s is not an installed distribution; serving no release evidence",
        DISTRIBUTION,
    )

if __name__ == "__main__":
    connector.run(transport="streamable-http", host="127.0.0.1", port=int(sys.argv[1]))
