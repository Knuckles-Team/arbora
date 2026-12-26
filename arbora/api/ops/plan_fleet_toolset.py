"""The harness tool of a plan step (ARBORA-HOST-R038.11).

A module of its own: a start of arbora composes the plan operations and needs no agent
framework for that. The framework is loaded with the first run.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Annotated, Any

from pydantic import Field
from pydantic_ai import RunContext
from pydantic_ai.toolsets import FunctionToolset

__all__ = ["fleet_toolset"]

_Arguments = Annotated[
    dict[str, Any],
    Field(description="The arguments of the tool as one object, by their names."),
]
FleetCall = Callable[[str, str, str, dict[str, Any]], Awaitable[dict[str, Any]]]


def fleet_toolset(call: FleetCall) -> FunctionToolset[Any]:
    """One tool, ``fleet_call``, that hands each call on under the task of its run."""

    async def fleet_call(
        ctx: RunContext[Any], server: str, tool: str, arguments: _Arguments
    ) -> dict[str, Any]:
        """Call one governed fleet tool. Returns {ok, result} or {ok, error}."""
        task_id = str(getattr(ctx.deps, "task_id", None) or "task")
        return await call(task_id, server, tool, arguments)

    return FunctionToolset([fleet_call])
