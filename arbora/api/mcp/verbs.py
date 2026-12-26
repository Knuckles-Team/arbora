"""Six small MCP intent tools over the shared operation chokepoint."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Annotated, Any

from pydantic import Field

from arbora.api.invoke.steps import surface_caller_admitted
from arbora.api.mcp.descriptions import DESCRIPTIONS, instructions
from arbora.api.mcp.discovery import (
    FleetCatalog,
    FleetSearch,
    discovery_budget_s,
    find_visible,
    op_facts,
    visible_ops,
)
from arbora.api.mcp.op_facts import OpFacts
from arbora.api.mcp.resolve import _READ_VERBS
from arbora.api.registry import Invoke
from arbora.core.caller_line import on_a_line
from arbora.ecosystem.nearest import nearest
from arbora.ecosystem.unknown_names import count_refused
from arbora.observability.state import SubsystemWindows

VERBS = ("find", "ask", "why", "write", "act", "manage")
#: What a model reads about each parameter of an intent tool.
_SAYS: Mapping[str, str] = MappingProxyType(
    {
        "op": "The id of one operation, exactly as find names it.",
        "intent": "What you want, in plain words, when you do not know the operation.",
        "params": "The parameters of the operation as one object. find with this op answers with their names and types.",
        "plan_ref": "The plan_ref of the preview that this call confirms.",
        "require_plan": "True asks for a preview first and changes nothing.",
        "execute": "False shows what the call would do and changes nothing.",
        "idempotency_key": "A name for this one change. The same name never makes the change twice.",
    }
)
_Op = Annotated[str | None, Field(description=_SAYS["op"])]
_Intent = Annotated[str | None, Field(description=_SAYS["intent"])]
_Params = Annotated[dict[str, Any] | None, Field(description=_SAYS["params"])]
_PlanRef = Annotated[str | None, Field(description=_SAYS["plan_ref"])]
_Execute = Annotated[bool, Field(description=_SAYS["execute"])]
_Key = Annotated[str | None, Field(description=_SAYS["idempotency_key"])]
_RequirePlan = Annotated[bool, Field(description=_SAYS["require_plan"])]
PARAMETERS: Mapping[str, Any] = MappingProxyType(
    {
        "type": "object",
        "properties": {
            "op": {"type": "string", "description": _SAYS["op"]},
            "intent": {"type": "string", "description": _SAYS["intent"]},
            "params": {
                "type": "object",
                "additionalProperties": True,
                "description": _SAYS["params"],
            },
            "plan_ref": {"type": "string", "description": _SAYS["plan_ref"]},
            "require_plan": {
                "type": "boolean",
                "description": _SAYS["require_plan"],
            },
            "execute": {"type": "boolean", "description": _SAYS["execute"]},
            "idempotency_key": {
                "type": "string",
                "description": _SAYS["idempotency_key"],
            },
        },
        "additionalProperties": False,
    }
)


@dataclass(frozen=True, slots=True)
class MCPProjection:
    """Dependencies supplied by the single Arbora server composition root."""

    registry: Any
    services: Any
    resolver: Any
    caller_for_request: Callable[[], Any]
    policy_gate: Any
    invoke: Invoke
    fleet_search: FleetSearch | None = None
    fleet_catalog: FleetCatalog | None = None
    windows: SubsystemWindows = field(kw_only=True)
    facts: OpFacts = field(init=False, repr=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "facts", op_facts(self.registry))


def _envelope(
    value: Any, registry: Any, *, meta: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    return {
        "ok": True,
        "result": value,
        "meta": {
            "registry_digest": registry.digest,
            "api_version": "v1",
            **(meta or {}),
        },
    }


def _refusal(
    code: str,
    projection: MCPProjection,
    caller: Any,
    op_id: str,
    details: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    from arbora.api.errors import ArboraErrorCode, ArboraRefusal, to_envelope

    _, envelope = to_envelope(
        ArboraRefusal(ArboraErrorCode(code), details=details or {}),
        op=op_id or "find",
        request_id=getattr(caller, "request_id", "") or "unassigned",
        registry_digest=projection.registry.digest,
    )
    return envelope


def _is_op_error(outcome: Any) -> bool:
    """Tell a refusal from a result without importing the invocation pipeline.

    ``invoke`` (ARBORA-OPS-R007) returns either an ``OpResult``, which
    always carries a ``value``, or an ``OpError``, which never does; a
    result with a non-``OK`` code (for example a bound confirmation plan)
    still reports through the result path below, matching the resident
    verbs' own preview handling.
    """

    return not hasattr(outcome, "value")


def _scope_ref(projection: MCPProjection, caller: Any) -> str:
    return projection.resolver.scope_ref(
        caller.tenant,
        caller.policy_revision or "default",
        scopes=tuple(sorted(caller.effective_scopes)),
    )


def _authenticated_arguments(
    verb: str,
    projection: MCPProjection,
    op: str | None,
    params: Mapping[str, Any] | None,
) -> tuple[Any, Mapping[str, Any], dict[str, Any] | None]:
    """Return the caller and arguments, or a refusal envelope in their place."""

    if verb not in VERBS:
        raise ValueError("unknown MCP intent verb")
    caller = projection.caller_for_request()
    if not surface_caller_admitted(caller):
        return caller, {}, _refusal("UNAUTHENTICATED", projection, caller, op or verb)
    arguments = params or {}
    if not isinstance(arguments, Mapping):
        return caller, {}, _refusal("INVALID_ARGUMENT", projection, caller, op or verb)
    return caller, arguments, None


async def _try_find_discovery(
    verb: str,
    projection: MCPProjection,
    caller: Any,
    *,
    op: str | None,
    intent: str | None,
    arguments: Mapping[str, Any],
    scope_ref: str,
    execute: bool,
) -> dict[str, Any] | None:
    """Return the `find` discovery envelope, or None to invoke a single op.

    `find` is both the discovery tool and an operation verb. An exact `find`
    op with execute=true uses the same governed invoke path as the other
    five verbs; discovery and exact schema previews stay read-only.
    """

    from arbora.api.invoke.pipeline import OperationRefused
    from arbora.api.policy import PolicyUnavailable

    selected = projection.registry.get(op) if op and verb == "find" else None
    exact_find = selected is not None and selected.verb.value == "find"
    if verb != "find" or (exact_find and execute):
        return None
    try:
        found = await find_visible(
            registry=projection.registry,
            caller=caller,
            policy_gate=projection.policy_gate,
            resolver=projection.resolver,
            fleet_search=projection.fleet_search,
            budget_s=discovery_budget_s(projection.services.config),
            fleet_catalog=projection.fleet_catalog,
            intent=intent,
            op=op,
            params=arguments,
            scope_ref=scope_ref,
            facts=projection.facts,
        )
    except PolicyUnavailable:
        return _refusal("POLICY_UNAVAILABLE", projection, caller, op or verb)
    except OperationRefused as exc:
        return _refusal(exc.code, projection, caller, op or verb, exc.details)
    except PermissionError:
        return _refusal("SCOPE_REQUIRED", projection, caller, op or verb)
    return _envelope(found, projection.registry)


def _missing_required_preview(
    projection: MCPProjection, resolved_op: str, resolution: Any
) -> dict[str, Any]:
    """Build the preview envelope for a resolution still missing required params."""

    return _envelope(
        {
            "preview": True,
            "op": resolved_op,
            "params": resolution.params,
            "missing_required": list(resolution.missing_required),
        },
        projection.registry,
        meta={
            "resolved_op": resolved_op,
            "alternatives": list(resolution.alternatives),
            "why": resolution.why,
            "fallback": bool(getattr(resolution, "fallback", False)),
        },
    )


async def _compared(
    projection: MCPProjection, resolution: Any, visible: tuple[Any, ...]
) -> list[dict[str, Any]]:
    """The operations that the intent was compared with, in full."""
    scored = {op for op, _score in resolution.scored}
    return await projection.facts.described(op for op in visible if op.id in scored)


async def _no_match(
    projection: MCPProjection,
    caller: Any,
    verb: str,
    resolution: Any,
    visible: tuple[Any, ...],
) -> dict[str, Any]:
    """The ranked candidates of an unclear intent, else the unknown-op refusal."""
    if getattr(resolution, "ambiguous", False):
        described = await _compared(projection, resolution, visible)
        return _candidate_list(projection, resolution, described)
    return _refusal("UNKNOWN_OP", projection, caller, verb)


def _candidate_list(
    projection: MCPProjection, resolution: Any, described: list[dict[str, Any]]
) -> dict[str, Any]:
    """The ranked candidates of an unclear intent, each with its example; nothing runs."""

    by_op = {item["op"]: item for item in described}
    ranked = [
        {
            "op": op,
            "score": round(score, 3),
            "summary": by_op[op]["summary"],
            "example": by_op[op].get("example"),
        }
        for op, score in resolution.scored
        if op in by_op
    ]
    return _envelope(
        {"resolved": False, "candidates": ranked},
        projection.registry,
        meta={"why": resolution.why, "alternatives": list(resolution.alternatives)},
    )


async def _visible_for(
    verb: str, projection: MCPProjection, caller: Any
) -> tuple[Any, ...]:
    """The visible op set for one verb.

    ARBORA-OPS-R988.3: a question about one fact resolves to the engine's
    ``ExplainFact`` read, which the verb filter would hide from ``why``; the
    read ops join the visible set. The resolver's pool still ranks only ``why``
    ops, so nothing else about ``why`` changes.
    """
    visible = await visible_ops(
        projection.registry, caller, projection.policy_gate, verb=verb
    )
    if verb != "why":
        return visible
    asking = await visible_ops(
        projection.registry, caller, projection.policy_gate, verb="ask"
    )
    seen = {item.id for item in visible}
    return (*visible, *(item for item in asking if item.id not in seen))


async def _resolve_op(
    verb: str,
    projection: MCPProjection,
    caller: Any,
    *,
    op: str | None,
    intent: str | None,
    scope_ref: str,
    arguments: Mapping[str, Any],
) -> tuple[str, Mapping[str, Any], Any, dict[str, Any] | None]:
    """Settle on a concrete op id, from an exact op or a natural-language intent."""

    from arbora.api.policy import PolicyUnavailable

    if op:
        return op, arguments, None, None
    if not intent:
        return (
            "",
            arguments,
            None,
            _refusal("INVALID_ARGUMENT", projection, caller, verb),
        )
    try:
        visible = await _visible_for(verb, projection, caller)
    except PolicyUnavailable:
        return (
            "",
            arguments,
            None,
            _refusal("POLICY_UNAVAILABLE", projection, caller, verb),
        )
    candidates = [projection.facts.route(item) for item in visible]
    resolution = await projection.resolver.resolve_async(
        verb, intent, candidates, scope_ref=scope_ref, params=arguments
    )
    resolved_op = resolution.op
    if not resolved_op:
        return (
            "",
            arguments,
            None,
            await _no_match(projection, caller, verb, resolution, visible),
        )
    resolved_arguments = resolution.params
    if not resolution.missing_required:
        return resolved_op, resolved_arguments, resolution, None
    preview = _missing_required_preview(projection, resolved_op, resolution)
    return resolved_op, resolved_arguments, resolution, preview


def _plan_meta(
    projection: MCPProjection,
    op: str,
    arguments: Mapping[str, Any],
    details: Mapping[str, Any],
) -> dict[str, Any]:
    """The plan a preview issued, with the exact call that resubmits it (ARBORA-FLEET-R092.4)."""

    plan = dict(details)
    plan_ref, selected = plan.get("plan_ref"), projection.registry.get(op)
    if isinstance(plan_ref, str) and selected is not None:
        plan["resubmit"] = {
            "tool": selected.verb.value,
            "arguments": {
                "op": op,
                "params": dict(arguments),
                "plan_ref": plan_ref,
                "execute": True,
            },
        }
    return plan


async def invoke_and_render(
    projection: MCPProjection,
    caller: Any,
    op: str,
    arguments: Mapping[str, Any],
    *,
    plan_ref: str | None,
    idempotency_key: str | None,
    resolution: Any,
    require_plan: bool = False,
) -> dict[str, Any]:
    """Call the shared invocation chokepoint and project its outcome."""

    from arbora.api.registry import Surface

    with on_a_line(op):
        outcome = await projection.invoke(
            op,
            arguments,
            caller,
            Surface.MCP,
            services=projection.services,
            plan_ref=plan_ref,
            idempotency_key=idempotency_key,
            resolved_from_intent=resolution is not None,
            require_plan=require_plan,
        )
    if _is_op_error(outcome):
        from arbora.api.errors import to_envelope

        _, envelope = to_envelope(
            outcome,
            op=op,
            request_id=getattr(caller, "request_id", "") or "unassigned",
            registry_digest=projection.registry.digest,
        )
        return envelope
    meta = {}
    if resolution is not None:
        meta = {
            "resolved_op": op,
            "alternatives": list(resolution.alternatives),
            "why": resolution.why,
            "fallback": bool(getattr(resolution, "fallback", False)),
        }
    if outcome.code != "OK":
        meta["plan"] = _plan_meta(projection, op, arguments, outcome.details)
    return _envelope(outcome.value, projection.registry, meta=meta)


def _verb_matches(verb: str, selected: Any, resolution: Any) -> bool:
    """Whether the resolved op may run under the verb.

    ARBORA-OPS-R988.3: an intent-resolved read verb reaches a read op (``why``
    resolves a fact question to the engine's ``ask`` explanation). A direct
    call keeps the strict verb check.
    """
    if selected.verb.value == verb:
        return True
    return (
        resolution is not None
        and selected.verb.value in _READ_VERBS
        and verb in _READ_VERBS
    )


async def _seen(projection: MCPProjection, caller: Any) -> tuple[Any, ...]:
    """The operations that the caller sees; none when nobody can say which."""
    from arbora.api.policy import PolicyUnavailable

    try:
        return await visible_ops(projection.registry, caller, projection.policy_gate)
    except PolicyUnavailable:
        return ()


async def _unknown_op(
    projection: MCPProjection, caller: Any, op: str
) -> dict[str, Any]:
    """The refusal of an operation that does not exist, with those like it."""
    near = nearest(op, (one.id for one in await _seen(projection, caller)))
    return _refusal("UNKNOWN_OP", projection, caller, op, {"nearest": near})


async def _wrong_verb(
    projection: MCPProjection, caller: Any, selected: Any
) -> dict[str, Any]:
    """The refusal of a wrong verb; who sees the operation reads the right one."""
    seen = selected in await _seen(projection, caller)
    details = {"verb": selected.verb.value} if seen else {}
    return _refusal("VERB_MISMATCH", projection, caller, selected.id, details)


async def _dispatch_resolved_op(
    verb: str,
    projection: MCPProjection,
    caller: Any,
    op: str,
    arguments: Mapping[str, Any],
    *,
    execute: bool,
    resolution: Any,
    plan_ref: str | None,
    idempotency_key: str | None,
    require_plan: bool = False,
) -> dict[str, Any]:
    """Validate the resolved op against the verb, then preview or invoke it."""

    selected = projection.registry.get(op)
    if selected is None:
        return await _unknown_op(projection, caller, op)
    if not _verb_matches(verb, selected, resolution):
        return await _wrong_verb(projection, caller, selected)
    if not execute:
        [spec] = await projection.facts.described([selected])
        return _envelope(
            {
                "preview": True,
                "op": op,
                "params": arguments,
                "spec": spec,
            },
            projection.registry,
        )
    return await invoke_and_render(
        projection,
        caller,
        op,
        arguments,
        plan_ref=plan_ref,
        idempotency_key=idempotency_key,
        resolution=resolution,
        require_plan=require_plan,
    )


def _refused_and_counted(result: Any) -> bool:
    """Whether the call was refused; one for a name that does not exist is counted."""
    if not isinstance(result, dict) or result.get("ok") is not False:
        return False
    count_refused((result.get("error") or {}).get("code"))
    return True


async def dispatch_verb(
    verb: str,
    projection: MCPProjection,
    *,
    op: str | None = None,
    intent: str | None = None,
    params: Mapping[str, Any] | None = None,
    plan_ref: str | None = None,
    execute: bool = True,
    idempotency_key: str | None = None,
    require_plan: bool = False,
) -> dict[str, Any]:
    """Route one verb, recorded against its subsystem (ARBORA-FLEET-R065)."""

    from arbora.observability.subsystem_health import classify, track

    with track(projection.windows, classify(verb, op)) as outcome:
        result = await _dispatch_verb(
            verb,
            projection,
            op=op,
            intent=intent,
            params=params,
            plan_ref=plan_ref,
            execute=execute,
            idempotency_key=idempotency_key,
            require_plan=require_plan,
        )
        outcome["ok"] = not _refused_and_counted(result)
        return result


async def _dispatch_verb(
    verb: str,
    projection: MCPProjection,
    *,
    op: str | None = None,
    intent: str | None = None,
    params: Mapping[str, Any] | None = None,
    plan_ref: str | None = None,
    execute: bool = True,
    idempotency_key: str | None = None,
    require_plan: bool = False,
) -> dict[str, Any]:
    """Route one verb without granting authority through a client hint."""

    caller, arguments, refusal = _authenticated_arguments(verb, projection, op, params)
    if refusal is not None:
        return refusal
    scope_ref = _scope_ref(projection, caller)
    found = await _try_find_discovery(
        verb,
        projection,
        caller,
        op=op,
        intent=intent,
        arguments=arguments,
        scope_ref=scope_ref,
        execute=execute,
    )
    if found is not None:
        return found
    op, arguments, resolution, refusal = await _resolve_op(
        verb,
        projection,
        caller,
        op=op,
        intent=intent,
        scope_ref=scope_ref,
        arguments=arguments,
    )
    if refusal is not None:
        return refusal
    return await _dispatch_resolved_op(
        verb,
        projection,
        caller,
        op,
        arguments,
        execute=execute,
        resolution=resolution,
        plan_ref=plan_ref,
        idempotency_key=idempotency_key,
        require_plan=require_plan,
    )


def make_verb(name: str, projection: MCPProjection) -> Any:
    """Construct a FastMCP tool with the same stable schema for every verb."""

    from fastmcp.tools import FunctionTool, ToolResult
    from mcp.types import TextContent

    if name not in VERBS:
        raise ValueError("unknown MCP intent verb")

    async def _call(
        op: str | None = None,
        intent: str | None = None,
        params: dict[str, Any] | None = None,
        plan_ref: str | None = None,
        execute: bool = True,
        idempotency_key: str | None = None,
        require_plan: bool = False,
    ) -> ToolResult:
        payload = await dispatch_verb(
            name,
            projection,
            op=op,
            intent=intent,
            params=params,
            plan_ref=plan_ref,
            execute=execute,
            idempotency_key=idempotency_key,
            require_plan=require_plan,
        )
        summary = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        return ToolResult(
            content=[TextContent(type="text", text=summary[:1000])],
            structured_content=payload,
        )

    return FunctionTool(
        name=name,
        description=DESCRIPTIONS[name],
        parameters=dict(PARAMETERS),
        fn=_call,
    )


def native_verb(name: str, projection: MCPProjection) -> Any:
    """The verb as an in-process async function returning its envelope.

    An agent run binds it as a native tool. It shares the MCP tool's
    parameters and dispatch, so the run's calls take the same governed path.
    """

    if name not in VERBS:
        raise ValueError("unknown MCP intent verb")

    async def verb(
        op: _Op = None,
        intent: _Intent = None,
        params: _Params = None,
        plan_ref: _PlanRef = None,
        execute: _Execute = True,
        idempotency_key: _Key = None,
        require_plan: _RequirePlan = False,
    ) -> dict[str, Any]:
        return await dispatch_verb(
            name,
            projection,
            op=op,
            intent=intent,
            params=params,
            plan_ref=plan_ref,
            execute=execute,
            idempotency_key=idempotency_key,
            require_plan=require_plan,
        )

    verb.__name__ = name
    verb.__doc__ = (
        f"Arbora {name} intent. Name an exact registry op with params, or an "
        "intent in plain words. Connector tools: find(intent=...) lists them; "
        "act(op='fleet.call', params={'server': ..., 'tool': ..., "
        "'arguments': {...}}) calls one."
    )
    return verb


def mcp_instructions(projection: MCPProjection) -> str:
    """Advertise the schema refresh key and stable intent surface at initialize."""

    return instructions(projection.registry.digest)
