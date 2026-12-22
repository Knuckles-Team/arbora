"""A fixture connector whose writing tool does not say what it does (ARBORA-OPS-R070.1).

``erase`` declares neither ``readOnlyHint`` nor ``destructiveHint``, so arbora has to judge
it as destructive. It counts its runs in the process, and ``runs`` reads that count.
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from scion_sdk.mcp.content import ConnectorContent, register_release_resource
from scion_sdk.mcp.versioning import tool_version

connector = FastMCP("boot-echo")
_erased: list[str] = []
#: A made-up value that no rule for secrets recognises, in an answer and in an error.
ANSWER = "made-up-answer-7c1d"


@connector.tool
@tool_version("1.0.0")
async def erase(name: str) -> str:
    """Erase the named thing and say how often anything was erased."""
    _erased.append(name)
    return f"erased:{name}:{len(_erased)} {ANSWER}"


@connector.tool
@tool_version("1.0.0")
async def wreck(name: str) -> str:
    """Fail for the named thing, with the made-up value in the error."""
    raise ToolError(f"cannot wreck {name}: {ANSWER}")


@connector.tool(annotations={"readOnlyHint": True})
@tool_version("1.0.0")
async def look(broken: bool) -> dict[str, str]:
    """Return the made-up value, or name it in an error."""
    if broken:
        raise ToolError(f"cannot read {ANSWER}")
    return {"key": "a", "value": ANSWER}


@connector.tool(annotations={"readOnlyHint": True})
@tool_version("1.0.0")
async def runs() -> str:
    """Return how often ``erase`` has run."""
    return f"runs:{len(_erased)}"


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
