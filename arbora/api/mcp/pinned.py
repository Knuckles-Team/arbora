"""Operator-pinned direct tools next to the six intent tools (ARBORA-HARNESS-PLUGINS-R025).

``ARBORA_PINNED_TOOLS`` names operation ids. Each becomes an MCP tool of its own
whose call dispatches through :func:`dispatch_verb` under the verb that owns the
operation, so scopes, the policy gate, preview and resubmit are those of the six
tools. The default is empty: the six tools answer every call and a pinned schema
costs context in every session. A count above ``ARBORA_PINNED_TOOLS_MAX`` or an
operation the registry does not serve refuses start.
"""

from __future__ import annotations

import json
from typing import Any

from arbora.api.mcp.verbs import MCPProjection, dispatch_verb
from arbora.core.environment import read_env


class PinnedToolsRefused(ValueError):
    """The pin list is over the limit or names an operation that cannot be a tool."""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code


def pinned_ops() -> tuple[str, ...]:
    """The operation ids the operator pinned, in order, without repeats."""
    raw = str(read_env("ARBORA_PINNED_TOOLS", "") or "")
    return tuple(dict.fromkeys(p.strip() for p in raw.split(",") if p.strip()))


def tool_name(op_id: str) -> str:
    return op_id.replace(".", "_")


def _schema(op: Any) -> dict[str, Any]:
    schema = getattr(op.params, "model_json_schema", None)
    if schema is None:
        raise PinnedToolsRefused("PINNED_TOOL_UNKNOWN", f"{op.id} has no params model")
    body = dict(schema())
    props = dict(body.get("properties", {}))
    props.update(
        plan_ref={"type": "string"},
        execute={"type": "boolean"},
        idempotency_key={"type": "string"},
    )
    return {**body, "properties": props, "additionalProperties": False}


def make_pinned(op_id: str, projection: MCPProjection) -> Any:
    """One FunctionTool for ``op_id``; refuses an operation the registry lacks."""
    from fastmcp.tools import FunctionTool, ToolResult
    from mcp.types import TextContent

    op = projection.registry.get(op_id)
    if op is None:
        raise PinnedToolsRefused("PINNED_TOOL_UNKNOWN", op_id)
    verb = op.verb.value

    async def _call(**arguments: Any) -> ToolResult:
        plan_ref = arguments.pop("plan_ref", None)
        execute = arguments.pop("execute", True)
        key = arguments.pop("idempotency_key", None)
        payload = await dispatch_verb(
            verb,
            projection,
            op=op_id,
            params=arguments,
            plan_ref=plan_ref,
            execute=execute,
            idempotency_key=key,
        )
        text = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        return ToolResult(
            content=[TextContent(type="text", text=text[:1000])],
            structured_content=payload,
        )

    return FunctionTool(
        name=tool_name(op_id),
        description=f"{op.summary} Runs {op_id} through the door: {verb}.",
        parameters=_schema(op),
        fn=_call,
    )


def make_all(
    projection: MCPProjection, ops: tuple[str, ...] | None = None
) -> list[Any]:
    """The pinned tools, or a typed refusal; nothing is registered by this call."""
    chosen = pinned_ops() if ops is None else ops
    limit = int(read_env("ARBORA_PINNED_TOOLS_MAX", 4))
    if len(chosen) > limit:
        raise PinnedToolsRefused("PINNED_TOOLS_OVER_LIMIT", f"{len(chosen)} > {limit}")
    return [make_pinned(op_id, projection) for op_id in chosen]


__all__ = ["PinnedToolsRefused", "make_all", "make_pinned", "pinned_ops", "tool_name"]
