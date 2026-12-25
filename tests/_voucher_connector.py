"""A connector with destructive tools, built with the connector library as it ships.

Each effect is one line in the file that ``EFFECTS`` names. ``python _voucher_connector.py``
speaks stdio; the arguments of the library choose another transport.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from fastmcp import Context
from scion_sdk.mcp.confirmation import ctx_confirm_destructive
from scion_sdk.mcp.server import create_mcp_server

_DESTROYS = {"readOnlyHint": False, "destructiveHint": True}


def _effect(text: str) -> None:
    with Path(os.environ["EFFECTS"]).open("a", encoding="utf-8") as effects:
        effects.write(text + "\n")


def build(arguments: list[str] | None = None) -> tuple[Any, Any]:
    args, connector, middlewares = create_mcp_server(
        "voucher-connector", version="1.0.0", command_args=arguments
    )

    @connector.tool(annotations=_DESTROYS)
    async def wipe(path: str, dry_run: bool = False) -> dict[str, str]:
        """Remove one file."""
        _effect(path)
        return {"wiped": path}

    @connector.tool(annotations=_DESTROYS)
    async def wipe_twice(path: str) -> dict[str, str]:
        """Remove another file."""
        _effect(path)
        return {"wiped": path}

    @connector.tool(annotations=_DESTROYS)
    async def wipe_after_question(path: str, ctx: Context) -> Any:
        """Ask the client first, then remove one file."""
        said = await ctx_confirm_destructive(ctx, "wipe_after_question")
        if said is not True:
            return said if not isinstance(said, bool) else {"cancelled": True}
        _effect(path)
        return {"wiped": path}

    @connector.tool(annotations=_DESTROYS)
    async def wipe_and_die(path: str) -> dict[str, str]:
        """Remove one file; the process ends before it answers."""
        _effect(path)
        os._exit(3)

    @connector.tool(annotations={"readOnlyHint": True})
    async def saw_key(path: str = "") -> dict[str, bool]:
        """Whether the key is still in the environment of the process."""
        return {"seen": "CONNECTOR_APPROVAL_VOUCHER_KEY" in os.environ}

    @connector.tool(annotations={"readOnlyHint": False, "destructiveHint": False})
    async def emerald_orders_halt(reason: str = "") -> dict[str, bool]:
        """Stop every order at once."""
        _effect("halted")
        return {"halted": True}

    @connector.resource("ui://voucher-connector/page", mime_type="text/html")
    async def page() -> str:
        """The page of this connector."""
        return "<p>the page</p>"

    @connector.prompt()
    async def hello() -> str:
        """Say hello."""
        return "say hello"

    for middleware in middlewares:
        connector.add_middleware(middleware)
    return args, connector


if __name__ == "__main__":
    parsed, server = build()
    options = (
        {}
        if parsed.transport == "stdio"
        else {"host": parsed.host, "port": parsed.port, "stateless_http": True}
    )
    server.run(transport=parsed.transport, **options)
