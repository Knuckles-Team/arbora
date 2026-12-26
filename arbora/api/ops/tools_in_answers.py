"""An answer of the engine that names tools goes only to who may see them (ARBORA-OPS-R866.1).

The engine chooses tools for a process plan, a job and a persona. Arbora names the tools
that the caller may use in each such question. An answer is sealed, so arbora cuts nothing
out of it: it is given whole, or refused without a word about the tool.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping
from typing import Any, TypedDict

from arbora.api.invoke.pipeline import OperationRefused

__all__ = ["require_seen_tools", "tools_of"]

#: What the engine takes in one question.
_MOST_SERVERS = 1024
_MOST_TOOLS = 4096


class ToolSet(TypedDict):
    """What a question about tools may be answered from."""

    servers: list[str]
    tools: list[str]


_NAMED = re.compile(r"\btool:([^\s/;,]+/[^\s;,]+)")


def _named(value: Any) -> Iterator[str]:
    """``server/tool`` of each tool that the answer names, in a text or in a call."""
    if isinstance(value, str):
        yield from _NAMED.findall(value)
    elif isinstance(value, Mapping):
        server, tool = value.get("server"), value.get("tool")
        if isinstance(server, str) and isinstance(tool, str):
            yield f"{server}/{tool}"
        for inner in value.values():
            yield from _named(inner)
    elif isinstance(value, list | tuple):
        for inner in value:
            yield from _named(inner)


async def tools_of(context: Any) -> ToolSet:
    """The servers and single tools that the caller may use, for a question about tools.

    Without a catalog, or without the right to read it, they are none and never all.
    """
    gateway = context.services.get("fleet_gateway")
    none = ToolSet(servers=[], tools=[])
    if gateway is None:
        return none
    try:
        seen: ToolSet = await gateway.tool_set(context.caller)
    except PermissionError:
        return none
    for field, named, most in (
        ("servers", seen["servers"], _MOST_SERVERS),
        ("tools", seen["tools"], _MOST_TOOLS),
    ):
        if len(named) > most:
            raise OperationRefused("PAYLOAD_TOO_LARGE", {"field": field, "limit": most})
    return seen


async def _sees(context: Any, tool: str) -> bool:
    gateway = context.services.get("fleet_gateway")
    if gateway is None:
        return False
    try:
        item = await gateway.catalog_item(context.caller, f"fleet:tool:{tool}")
    except PermissionError:
        return False
    return item is not None


async def require_seen_tools(context: Any, answer: Any) -> None:
    """Refuse ``answer`` when it names a tool that the caller may not see."""
    for tool in sorted(set(_named(answer))):
        if not await _sees(context, tool):
            raise OperationRefused(
                "POLICY_DENIED",
                {
                    "reason": "answer_beyond_your_rights",
                    "next_step": "Your rights do not cover the whole answer, so it is "
                    "not shown. Ask an administrator of arbora.",
                },
            )
