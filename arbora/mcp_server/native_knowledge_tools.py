"""The flag and friction tools a harness run binds natively (ARBORA-OPS-R950.1).

CONCEPT:ARBORA-HOST.harness.host-bindings

The harness binds ``knowledge_flag`` and ``skills_friction_report`` in every run
and refuses a plan before it starts when the host does not serve both
(``FLAG_TOOL_UNBOUND``). Arbora serves them as two native tools whose calls go
through the served ``act`` intent, so each one takes the same governed path as an
MCP client's call: the verified session, the grant check and the engine refusal
codes of ``knowledge.flag.raise`` and ``skills.friction.report``.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from arbora.pin_lag.meristem import knowledge_tools as _harness_contract

KNOWLEDGE_TOOL_NAMES: tuple[str, ...] = (
    _harness_contract().FLAG_TOOL,
    _harness_contract().FRICTION_TOOL,
)

#: One served call: ``(verb name, kwargs) -> envelope`` through the run's identity.
IntentCall = Callable[[str, dict[str, Any]], Any]


def knowledge_tool_functions(
    call_intent: IntentCall, *, run_id: str
) -> dict[str, Callable[..., Any]]:
    """The two tool functions of one run, each calling through ``act``."""

    async def call(operation: str, arguments: Mapping[str, Any]) -> Mapping[str, Any]:
        envelope = await call_intent(
            "act", {"op": operation, "params": dict(arguments)}
        )
        if not isinstance(envelope, Mapping) or envelope.get("ok") is not True:
            error = envelope.get("error") if isinstance(envelope, Mapping) else None
            code = error.get("code") if isinstance(error, Mapping) else None
            raise RuntimeError(f"{operation} refused: {code or 'UNAVAILABLE'}")
        result = envelope.get("result")
        value = result.get("value") if isinstance(result, Mapping) else None
        return value if isinstance(value, Mapping) else {}

    return _harness_contract().build_knowledge_tools(
        call, run_id=run_id, trace_node_id=lambda: run_id
    )


def _knowledge_names(tool_names: list[str]) -> tuple[str, ...]:
    return tuple(name for name in tool_names if name in KNOWLEDGE_TOOL_NAMES)


def _empty_toolset(toolset_id: str) -> Any:
    from pydantic_ai.toolsets.function import FunctionToolset

    return FunctionToolset(id=toolset_id, metadata={"arbora_native": True})


def build_run_toolset(
    tool_names: list[str],
    toolset_id: str,
    build_served: Callable[[list[str]], Any],
    call_intent_for: Callable[[str], IntentCall],
) -> Any:
    """One run's native toolset: the served tools plus the flag and friction tools.

    ``build_served`` builds the toolset of the names the host serves from its own
    tables; ``call_intent_for(run_id)`` is the served intent call of that run.
    """
    from pydantic_ai import Tool

    knowledge = _knowledge_names(tool_names)
    served = [name for name in tool_names if name not in knowledge]
    if not knowledge:
        return build_served(served)
    run_id = toolset_id[4:] if toolset_id.startswith("run-") else ""
    toolset = build_served(served) if served else _empty_toolset(toolset_id)
    functions = knowledge_tool_functions(call_intent_for(run_id), run_id=run_id)
    for name in knowledge:
        toolset.add_tool(Tool(functions[name], name=name))
    return toolset
