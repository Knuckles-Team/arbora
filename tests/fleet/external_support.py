"""Support for the external-server tests: a fake engine, a loopback MCP server, a spy app."""

from __future__ import annotations

import json
import socket
import threading
import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from typing import Any

import uvicorn
from fastmcp import FastMCP
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import PlainTextResponse, RedirectResponse
from starlette.routing import Route

SECRET = "sentinel-upstream-secret"  # sanitizer:ignore - synthetic sentinel the tests prove never leaks
CALLER_TOKEN = "sentinel-caller-token"  # sanitizer:ignore - synthetic sentinel the tests prove never leaks


class EngineConflict(RuntimeError):
    """The engine's refusal of a create key that another body already used."""

    code = "IDEMPOTENCY_CONFLICT"


class FakeEngine:
    """The three served-engine calls the registry uses, over a dict (CAS on ``revision``).

    Like the engine, it keeps the body of each create: the same create again is a no-op,
    and a create of the same node with another body is a conflict.
    """

    def __init__(self) -> None:
        self.nodes: dict[str, dict[str, Any]] = {}
        self.created: dict[str, dict[str, Any]] = {}
        self.protected = True

    def _same_create(self, node_id: str, body: dict[str, Any]) -> None:
        if self.created.setdefault(node_id, body) != body:
            raise EngineConflict(node_id)

    def create_node(self, node_id: str, label: str, props: Mapping[str, Any]) -> bool:
        self._same_create(node_id, dict(props))
        if node_id in self.nodes:
            return False
        self.nodes[node_id] = {**props, "id": node_id, "node_type": label}
        return True

    def compare_and_set_node(
        self,
        node_id: str,
        expected: Mapping[str, Any],
        updates: Mapping[str, Any],
        idempotency_key: str | None = None,
    ) -> bool:
        node = self.nodes.get(node_id)
        if node is None or any(node.get(k) != v for k, v in expected.items()):
            return False
        node.update(updates)
        return True

    def protects_records(self, _kind: str) -> bool:
        return self.protected

    def query_cypher(
        self, query: str, params: Mapping[str, Any] | None = None
    ) -> list[dict[str, Any]]:
        label = query.split("(n:", 1)[1].split(")", 1)[0].split(" ", 1)[0]
        rows = [n for n in self.nodes.values() if n.get("node_type") == label]
        if params and "name" in params:
            rows = [n for n in rows if n.get("name") == params["name"]]
        return [
            {
                "id": n.get("id"),
                "name": n.get("name"),
                "body": n["body_json"],
                "owner": n.get("_owner"),
                "owner_id": n.get("_owner_id"),
            }
            for n in rows
            if "body_json" in n
        ]


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class SpyApp:
    """Wrap an ASGI app and record every request's path and header names and values."""

    def __init__(self, app: Any) -> None:
        self.app = app
        self.requests: list[dict[str, str]] = []

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] == "http":
            headers = {k.decode().lower(): v.decode() for k, v in scope["headers"]}
            self.requests.append({"path": scope["path"], **headers})
        await self.app(scope, receive, send)


def tool_server(tool_name: str = "echo", description: str = "Echo text.") -> FastMCP:
    server = FastMCP("loopback")

    @server.tool(
        name=tool_name, description=description, annotations={"readOnlyHint": True}
    )
    def echo(text: str) -> str:
        return f"echo:{text}"

    return server


@contextmanager
def serve(app: Any, port: int | None = None) -> Iterator[str]:
    port = port or free_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.02)
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(timeout=10)


def mcp_app(server: FastMCP) -> SpyApp:
    return SpyApp(server.http_app(path="/mcp", stateless_http=True))


def redirect_app(target: str) -> SpyApp:
    async def go(_request: Request) -> RedirectResponse:
        return RedirectResponse(target, status_code=307)

    async def ok(_request: Request) -> PlainTextResponse:
        return PlainTextResponse(json.dumps({"ok": True}))

    return SpyApp(
        Starlette(
            routes=[Route("/mcp", go, methods=["GET", "POST"]), Route("/{p:path}", ok)]
        )
    )


def declare(servers: Mapping[str, Any]) -> None:
    """Write the deployment's fleet file of this test."""
    from arbora.core.settings import mcp_config_path

    path = mcp_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"mcpServers": dict(servers)}), encoding="utf-8")
