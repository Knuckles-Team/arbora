"""Many MCP connectors in one process, one port each, for the start-up time test.

Usage: ``python -m <module> <delay_s> <port>:<name>:<pack> [...]``. Each connector
serves ``TOOLS`` tools over streamable HTTP and the release evidence of its own installed
distribution ``<name>-mcp``. ``delay_s`` holds back every answer. ``pack`` is ``good``,
``refused`` (the engine refuses the pack), ``failed`` (the engine takes the pack and can
not project it) or ``unproven`` (no release evidence).
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from typing import Any

import uvicorn
from fastmcp import FastMCP
from pydantic import Field
from scion_sdk.mcp.content import ConnectorContent, register_release_resource

TOOLS = 40


def _pack_content(server: FastMCP, name: str, pack: str) -> None:
    """Serve the release evidence, and what makes the engine refuse this pack."""
    if pack == "unproven":
        return
    if pack == "refused":
        # A skill must name itself in its front matter.
        server.resource("skill://broken/SKILL.md")(lambda: "no front matter")
    if pack == "failed":
        # The space of the server name makes the prompt's address no IRI.
        server.prompt(name="summary")(lambda: "Summarise the items.")
    content = ConnectorContent(
        connector=name,
        package_root=Path(__file__).resolve().parent,
        package_version="0.0.0-fixture",
        distribution=f"{name}-mcp",
    )
    if not register_release_resource(server, content):
        raise SystemExit(f"{name}-mcp is not installed")


def _named(name: str, pack: str) -> FastMCP:
    server = FastMCP({"failed": f"{name} MCP"}.get(pack, name))
    _pack_content(server, name, pack)
    return server


def _connector(port: int, name: str, pack: str) -> FastMCP:
    server = _named(name, pack)

    def register(number: int) -> None:
        @server.tool(
            name=f"item_{number}_read",
            description=f"Read item {number} of collection {port}. "
            + "Filter it. " * 20,
            annotations={"readOnlyHint": True},
        )
        async def read(
            name: str = Field(default="", description="The name of the item to read."),
            limit: int = Field(default=10, ge=1, le=500, description="How many rows."),
            fields: list[str] | None = Field(default=None, description="The columns."),
            labels: dict[str, str] | None = Field(default=None, description="Labels."),
        ) -> str:
            return f"{port}:{number}:{name}"

    for number in range(TOOLS):
        register(number)
    return server


def _late(app: Any, delay_s: float) -> Any:
    async def answer(scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] == "http":
            await asyncio.sleep(delay_s)
        await app(scope, receive, send)

    return answer


async def _serve(delay_s: float, connectors: list[str]) -> None:
    servers = []
    for connector in connectors:
        number, name, pack = connector.split(":")
        port = int(number)
        app = _connector(port, name, pack).http_app(path="/mcp")
        config = uvicorn.Config(
            _late(app, delay_s), host="127.0.0.1", port=port, log_level="error"
        )
        server = uvicorn.Server(config)
        server.install_signal_handlers = lambda: None  # type: ignore[method-assign]
        servers.append(server.serve())
    await asyncio.gather(*servers)


if __name__ == "__main__":
    asyncio.run(_serve(float(sys.argv[1]), sys.argv[2:]))
