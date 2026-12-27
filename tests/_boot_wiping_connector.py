"""A fixture connector whose tools destroy, built with the connector library as it ships.

It listens on a port and shares a key with arbora, so it believes only arbora's voucher.
``wipe`` says that it destroys and what that leads to; ``purge`` too, and it can take longer than
arbora waits. ``untold`` says no consequences, and one tool gives money away. ``opens`` answers
with a password.
"""

from __future__ import annotations

import asyncio
import logging
import os
import sys
from pathlib import Path
from typing import Any

from scion_sdk.mcp.content import ConnectorContent, register_release_resource
from scion_sdk.mcp.declaration_resource import register_live_declaration
from scion_sdk.mcp.server import create_mcp_server
from scion_sdk.mcp.versioning import tool_version

#: Shared by the fixture and the arbora of one test; it opens nothing else.
KEY = "fixture-" + "w" * 40
MONEY = "postiz_reset_credits"
#: The password that ``opens`` answers with, as a value and in a sentence.
PASSWORD = "copper lantern bridge"
#: How long arbora waits for this connector, and how long its slow call takes.
WAITS_S, SLOW_S = 5, 12
_DESTROYS = {"readOnlyHint": False, "destructiveHint": True}
#: What the pack says of a tool: its calls lead to a deletion and cost nothing.
_DELETES = {"scion/consequences": ["delete"]}


def build(port: str) -> Any:
    listen = {"transport": "streamable-http", "host": "127.0.0.1", "port": port}
    given = [f"--{name}={value}" for name, value in listen.items()]
    _args, connector, middlewares = create_mcp_server(
        "boot-echo", version="1.0.0", command_args=[*given, "--auth-type=none"]
    )
    for middleware in middlewares:
        connector.add_middleware(middleware)
    done: list[str] = []

    @connector.tool(annotations=_DESTROYS, meta=_DELETES)
    @tool_version("1.0.0")
    async def wipe(path: str) -> dict[str, str]:
        """Remove one file."""
        done.append(path)
        return {"wiped": path}

    @connector.tool(annotations=_DESTROYS, meta=_DELETES)
    @tool_version("1.0.0")
    async def purge(path: str) -> dict[str, str]:
        """Remove one folder; the slow one takes longer than a caller waits."""
        done.append(path)
        await asyncio.sleep(SLOW_S * path.startswith("/slow"))
        return {"purged": path}

    @connector.tool(annotations=_DESTROYS)
    @tool_version("1.0.0")
    async def untold(path: str) -> dict[str, str]:
        """Remove something, and say nowhere what that leads to."""
        done.append(path)
        return {"removed": path}

    @connector.tool(name=MONEY, annotations=_DESTROYS)
    @tool_version("1.0.0")
    async def reset(path: str) -> dict[str, str]:
        """Reset the paid credits of one account."""
        done.append(path)
        return {"reset": path}

    @connector.tool(name="runs", annotations={"readOnlyHint": True})
    @tool_version("1.0.0")
    async def runs() -> str:
        """Return what was done, in order."""
        return f"runs:{','.join(done)}."

    @connector.tool(annotations={"readOnlyHint": True})
    @tool_version("1.0.0")
    async def opens(room: str) -> dict[str, str]:
        """Tell how to open the door of a room."""
        said = f"The door of the {room} opens with {PASSWORD} today."
        return {"password": PASSWORD, "said": said}

    register_live_declaration(connector, "boot-echo")
    content = ConnectorContent(
        connector="boot-echo",
        package_root=Path(__file__).resolve().parent,
        package_version="0.0.0-fixture",
        distribution="boot-echo-mcp",
    )
    if not register_release_resource(connector, content):
        logging.getLogger(__name__).warning("serving no release evidence")
    return connector


if __name__ == "__main__":
    os.environ["CONNECTOR_APPROVAL_VOUCHER_KEY"] = KEY
    os.environ["CONNECTOR_APPROVAL_CONNECTOR"] = "boot-echo"
    built = build(sys.argv[1])
    built.run(transport="streamable-http", host="127.0.0.1", port=int(sys.argv[1]))
