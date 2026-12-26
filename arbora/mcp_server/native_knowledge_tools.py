"""The flag and friction tools a harness run binds natively (ARBORA-OPS-R950.1).

CONCEPT:ARBORA-HOST.harness.host-bindings

The harness binds ``knowledge_flag`` and ``skills_friction_report`` in every run
and refuses a plan before it starts when the host does not serve both
(``FLAG_TOOL_UNBOUND``). Arbora serves them as two native tools whose calls go
through the served ``write`` intent, so each one takes the same governed path as an
MCP client's call: the verified session, the grant check and the engine refusal
codes of ``knowledge.flag.raise`` and ``skills.friction.report``.
"""

from __future__ import annotations

import functools
import hashlib
import json
from collections.abc import Callable, Mapping
from types import MappingProxyType
from typing import Any

from arbora.core.answer_json import answer_default
from arbora.pin_lag.meristem import knowledge_tools as _harness_contract

KNOWLEDGE_TOOL_NAMES: tuple[str, ...] = (
    _harness_contract().FLAG_TOOL,
    _harness_contract().FRICTION_TOOL,
)

_GO_ON = "The report is not filed. Go on with your task; do not send it again."

#: The engine does not know a run of arbora before it ends (ARBORA-OPS-R950.2). The harness
#: refuses a run without the tool, so it stays there and says so.
_NOT_YET: Mapping[str, dict[str, str]] = MappingProxyType(
    {
        "FLAG_RUN_UNKNOWN": {
            "code": "NOT_AVAILABLE",
            "next": "Flags can not be filed from a run in this version. Name what is wrong "
            "in your answer instead, and do not send the flag again.",
        }
    }
)

#: One served call: ``(verb name, kwargs) -> envelope`` through the run's identity.
IntentCall = Callable[[str, dict[str, Any]], Any]


def knowledge_tool_functions(
    call_intent: IntentCall, *, run_id: str
) -> dict[str, Callable[..., Any]]:
    """The two tool functions of one run, each calling its served write.

    A refusal is the tool's answer, so that a report that can not be filed never ends the
    run it reports about.
    """

    async def call(operation: str, arguments: Mapping[str, Any]) -> Mapping[str, Any]:
        params = _params(operation, arguments)
        request = {
            "op": operation,
            "params": params,
            "execute": True,
            "idempotency_key": _key(run_id, operation, params),
        }
        envelope = await call_intent("write", request)
        if not isinstance(envelope, Mapping) or envelope.get("ok") is not True:
            raise _NotFiled(operation, _code(envelope))
        result = envelope.get("result")
        value = result.get("value") if isinstance(result, Mapping) else None
        return value if isinstance(value, Mapping) else {}

    built = _harness_contract().build_knowledge_tools(
        call, run_id=run_id, trace_node_id=lambda: run_id
    )
    return dict(zip(built, map(_answering, built.values()), strict=True))


class _NotFiled(RuntimeError):
    def __init__(self, operation: str, code: str) -> None:
        super().__init__(f"{operation} refused: {code}")
        self.code = code


def _code(envelope: Any) -> str:
    error = envelope.get("error") if isinstance(envelope, Mapping) else None
    code = error.get("code") if isinstance(error, Mapping) else None
    return str(code or "UNAVAILABLE")


def _params(operation: str, arguments: Mapping[str, Any]) -> dict[str, Any]:
    """The operation's own params of the engine body that the harness builds.

    The harness names the engine's inner action and an empty reporter; the operation knows
    the first and takes the second from the verified caller.
    """
    body = arguments.get("report", arguments)
    fields = _operation(operation).params.model_fields
    return {name: value for name, value in body.items() if name in fields}


def _operation(operation: str) -> Any:
    from arbora.api.ops import knowledge, skills_friction

    known = (*knowledge.operations(), *skills_friction.operations())
    return next(op for op in known if op.id == operation)


def _key(run_id: str, operation: str, params: Mapping[str, Any]) -> str:
    """One key per run and report: the time in it does not make it another one."""
    said = {name: value for name, value in params.items() if name != "at_ms"}
    text = json.dumps([run_id, operation, said], sort_keys=True, default=answer_default)
    return "run:" + hashlib.sha256(text.encode()).hexdigest()


def _said(code: str) -> dict[str, str]:
    """What the run reads: the engine's code, or that this version can not do it."""
    return _NOT_YET.get(code) or {"code": code, "next": _GO_ON}


def _answering(function: Callable[..., Any]) -> Callable[..., Any]:
    """``function`` with its schema, answering a refusal instead of raising it."""

    @functools.wraps(function)
    async def answer(*args: Any, **kwargs: Any) -> Any:
        try:
            return await function(*args, **kwargs)
        except _NotFiled as refused:
            return {"filed": False, **_said(refused.code)}

    return answer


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
