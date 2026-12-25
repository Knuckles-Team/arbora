"""An answer of the engine that names tools goes only to who may see them (ARBORA-OPS-R866.1).

The engine chooses tools for a process plan and for a persona from the whole tenant. Such
an answer is sealed, so arbora cuts nothing out of it: it is given whole, or refused
without a word about the tool.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping
from typing import Any

from arbora.api.invoke.pipeline import OperationRefused

__all__ = ["require_seen_tools"]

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
