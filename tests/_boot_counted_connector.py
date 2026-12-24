"""A fixture connector whose tools say how often each of them has run (ARBORA-FLEET-R101.41).

``one`` to ``five`` only read. ``asked`` answers the runs of all of them, so a test can ask
the connector itself, past arbora, whether a call has reached it. The prompt ``hello`` and
the resource ``PAGE`` count too.
"""

from __future__ import annotations

import json
import logging
import sys
from collections import Counter
from collections.abc import Awaitable, Callable
from pathlib import Path

from fastmcp import FastMCP
from scion_sdk.manifest.prompt_source import BLUEPRINT_META_KEY
from scion_sdk.mcp.content import ConnectorContent, register_release_resource
from scion_sdk.mcp.versioning import tool_version

PAGE = "ui://boot-echo/page"
#: A pack holds a prompt only with its blueprint.
BLUEPRINT = {
    BLUEPRINT_META_KEY: json.dumps(
        {
            "schema_version": "1.0",
            "type": "prompt",
            "task": "hello",
            "source": "boot-echo",
            "instructions": {"core_directive": "Say hello."},
        },
        sort_keys=True,
        separators=(",", ":"),
    )
}
NAMES = ("one", "two", "three", "four", "five")


def counted(name: str, runs: Counter[str]) -> Callable[[], Awaitable[str]]:
    async def tool() -> str:
        runs[name] += 1
        return f"{name}:{runs[name]}"

    return tool


def server(names: tuple[str, ...] = NAMES, grave: tuple[str, ...] = ()) -> FastMCP:
    """The connector with these tools; those in ``grave`` declare that they destroy."""
    connector, runs = FastMCP("boot-echo"), Counter[str]()
    for name in names:
        hints = {"readOnlyHint": name not in grave, "destructiveHint": name in grave}
        run = tool_version("1.0.0")(counted(name, runs))
        connector.tool(name=name, description=f"Read {name}.", annotations=hints)(run)

    connector.prompt(name="hello", description="Say hello.", meta=BLUEPRINT)(
        counted("hello", runs)
    )
    connector.resource(PAGE, name="page", mime_type="text/html")(counted("page", runs))

    @connector.tool(annotations={"readOnlyHint": True})
    @tool_version("1.0.0")
    async def asked() -> str:
        """Answer how often each tool has run."""
        return json.dumps(runs)

    return connector


if __name__ == "__main__":
    served = server()
    content = ConnectorContent(
        connector="boot-echo",
        package_root=Path(__file__).resolve().parent,
        package_version="0.0.0-fixture",
        distribution="boot-echo-mcp",
    )
    if not register_release_resource(served, content):
        logging.getLogger(__name__).warning("serving no release evidence")
    served.run(transport="streamable-http", host="127.0.0.1", port=int(sys.argv[1]))
