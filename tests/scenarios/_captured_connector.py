"""Serve released connectors from their packs: ``python -m <module> <port>:<name> [...]``.

Each one lists exactly the tools, prompts and content of its pack. A call goes to the
invented systems (``_use_case_systems``), so nothing here reaches a system behind a
connector. ``USE_CASE_PACKS`` names the directory of the packs. ``USE_CASE_ROOM`` names a
directory with the word that the values are drawn from (``seed``) and the calls that came
(``calls.jsonl``). A tool that its file ``refuses`` names does nothing and says so.
"""

from __future__ import annotations

import asyncio
import gzip
import json
import os
import sys
import time
from functools import lru_cache
from pathlib import Path
from typing import Any

import uvicorn
from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.prompts import Prompt, PromptResult
from fastmcp.resources import BinaryResource, TextResource
from fastmcp.tools import Tool, ToolResult
from mcp.types import ToolAnnotations
from pydantic import PrivateAttr
from scion_sdk.artifacts.delivered_pack import PACK_URI
from scion_sdk.mcp.content import ConnectorContent, register_release_resource

try:
    from _use_case_systems import ANSWERS, NotHeld, Systems
except ImportError:  # started as an installed distribution, which holds both files
    from use_case_systems import (  # type: ignore[no-redef]
        ANSWERS,
        NotHeld,
        Systems,
    )

_ROOM = Path(os.environ["USE_CASE_ROOM"])


@lru_cache(maxsize=4)
def _systems(seed: str) -> Systems:
    return Systems(seed)


def _refuses(tool: str) -> bool:
    path = _ROOM / "refuses"
    return path.exists() and tool in path.read_text().split()


def _held(
    connector: str, tool: str, systems: Systems, arguments: dict[str, Any]
) -> Any:
    """What the systems say; what they do not hold is an error and never an empty answer."""
    try:
        if tool not in ANSWERS:
            raise NotHeld(f"an answer of {tool}")
        return ANSWERS[tool](systems, arguments)
    except NotHeld as missing:
        why = f"This test system does not hold {missing}. Nothing was read or changed."
        with (_ROOM / "not-held.jsonl").open("a") as calls:
            line = {"at": time.time(), "connector": connector, "tool": tool}
            calls.write(json.dumps({**line, "arguments": arguments}) + "\n")
        raise ToolError(why) from None


def _answer(connector: str, tool: str, arguments: dict[str, Any]) -> Any:
    if _refuses(tool):
        raise ToolError("The system refused this call.")
    systems = _systems((_ROOM / "seed").read_text())
    said = _held(connector, tool, systems, arguments)
    line = {"at": time.time(), "connector": connector, "tool": tool}
    with (_ROOM / "calls.jsonl").open("a") as calls:
        calls.write(json.dumps({**line, "arguments": arguments, "answer": said}) + "\n")
    return said


class _Served(Tool):
    _connector: str = PrivateAttr(default="")

    async def run(self, arguments: dict[str, Any]) -> ToolResult:
        said = _answer(self._connector, self.name, arguments)
        content = json.dumps(said)
        if not self.output_schema:
            return ToolResult(content=content)
        structured = said
        if self.output_schema.get("x-fastmcp-wrap-result") and "result" not in said:
            structured = {"result": said}
        return ToolResult(content=content, structured_content=structured)


class _ServedPrompt(Prompt):
    async def render(self, arguments: dict[str, Any] | None = None) -> PromptResult:
        return PromptResult(self.description or self.name)


class _Pack:
    """The pack of one release: its index and the bytes behind it."""

    def __init__(self, path: Path) -> None:
        self.file = path.read_bytes()
        index, _, self._bytes = gzip.decompress(self.file).partition(b"\n")
        self.entries = json.loads(index)["pack"]["archive"]["entries"]

    def of(self, kind: str) -> list[dict[str, Any]]:
        return [entry for entry in self.entries if entry["kind"] == kind]

    def part(self, place: dict[str, Any]) -> bytes:
        return self._bytes[place["offset"] : place["offset"] + place["length"]]

    def body(self, entry: dict[str, Any]) -> Any:
        return json.loads(self.part(entry["body"]))


def _tool(connector: str, pack: _Pack, entry: dict[str, Any]) -> Tool:
    body, hints = pack.body(entry), entry["annotations"]
    served = _Served(
        name=entry["name"],
        description=body.get("description"),
        parameters=body["input_schema"],
        output_schema=body.get("output_schema"),
        annotations=ToolAnnotations(
            read_only_hint=hints["read_only_hint"],
            destructive_hint=hints["destructive_hint"],
            idempotent_hint=hints["idempotent_hint"],
            open_world_hint=hints["open_world_hint"],
        ),
    )
    served._connector = connector
    return served


def _served(name: str, package: str) -> FastMCP:
    pack = _Pack(Path(os.environ["USE_CASE_PACKS"]) / f"{name}.gz")
    server: FastMCP = FastMCP(name, dereference_schemas=False)
    for entry in pack.of("tool"):
        server.add_tool(_tool(name, pack, entry))
    for entry in pack.of("prompt"):
        server.add_prompt(_ServedPrompt(name=entry["name"]))
    for entry in pack.of("skill"):
        text = pack.part(entry["body"]).decode()
        server.add_resource(
            TextResource(uri=entry["uri"], name=entry["name"], text=text)
        )
    packed: dict[str, Any] = {"uri": PACK_URI, "name": PACK_URI, "data": pack.file}
    server.add_resource(BinaryResource(**packed))
    content = ConnectorContent(
        connector=name,
        package_root=Path(__file__).resolve().parent,
        package_version="0.0.0-fixture",
        distribution=package,
    )
    if not register_release_resource(server, content):
        raise SystemExit(f"{package} is not installed")
    return server


async def _serve(connectors: list[str]) -> None:
    running = []
    for connector in connectors:
        port, name, package = connector.split(":")
        app = _served(name, package).http_app(path="/mcp")
        config = uvicorn.Config(
            app, host="127.0.0.1", port=int(port), log_level="error"
        )
        running.append(uvicorn.Server(config).serve())
    await asyncio.gather(*running)


if __name__ == "__main__":
    asyncio.run(_serve(sys.argv[1:]))
