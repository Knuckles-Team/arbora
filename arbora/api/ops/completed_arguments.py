"""Arguments that arbora reads itself when the caller leaves them out (ARBORA-OPS-R912.1).

A closed list. The value is read before the preview and again when the caller confirms, so
the plan holds it, whoever approves reads it, and a change in between makes another plan.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from types import MappingProxyType
from typing import Any

__all__ = ["COMPLETED"]

Complete = Callable[[Any, Mapping[str, Any]], Awaitable[Mapping[str, Any]]]


async def _with_current_revision(
    context: Any, params: Mapping[str, Any]
) -> Mapping[str, Any]:
    """The engine retires only the revision that the caller names."""
    from arbora.api.ops.agent_library import current_entry

    if params.get("expected_revision") is not None or params["kind"] != "agent":
        return params
    entry = await current_entry(context, params["id"])
    return {**params, "expected_revision": entry["entry_revision"]}


COMPLETED: Mapping[str, Complete] = MappingProxyType(
    {"agents.library.delete": _with_current_revision}
)
