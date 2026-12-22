"""Many MCP connectors in one process, one port each, for the start-up time test.

Usage: ``python _boot_fleet.py <delay_s> <port> [<port> ...]``. Each connector serves
``TOOLS`` tools over streamable HTTP and proves no release, like one that was built
before release records existed. ``delay_s`` holds back every answer.
"""

from __future__ import annotations

import asyncio
import sys
from typing import Any

import uvicorn
from fastmcp import FastMCP
from pydantic import Field

TOOLS = 40


def _connector(port: int) -> FastMCP:
    server = FastMCP(f"load-{port}")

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


async def _serve(delay_s: float, ports: list[int]) -> None:
    servers = []
    for port in ports:
        app = _connector(port).http_app(path="/mcp")
        config = uvicorn.Config(
            _late(app, delay_s), host="127.0.0.1", port=port, log_level="error"
        )
        server = uvicorn.Server(config)
        server.install_signal_handlers = lambda: None  # type: ignore[method-assign]
        servers.append(server.serve())
    await asyncio.gather(*servers)


if __name__ == "__main__":
    asyncio.run(_serve(float(sys.argv[1]), [int(port) for port in sys.argv[2:]]))
