"""Six small MCP intent tools over the shared operation chokepoint."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any

from arbora.api.invoke.steps import surface_caller_admitted
from arbora.api.mcp.descriptions import VERB_DESCRIPTIONS
from arbora.api.mcp.discovery import (
    FleetCatalog,
    FleetSearch,
    describe_op,
    discovery_budget_s,
    find_visible,
    visible_ops,
)
from arbora.api.mcp.examples import PREVIEW_VERBS
from arbora.api.registry import Invoke
from arbora.observability.state import SubsystemWindows

VERBS = ("find", "ask", "why", "write", "act", "manage")
PARAMETERS: Mapping[str, Any] = MappingProxyType(
    {
        "type": "object",
        "properties": {
            "op": {"type": "string"},
            "intent": {"type": "string"},
            "params": {"type": "object", "additionalProperties": True},
            "plan_ref": {"type": "string"},
            "execute": {"type": "boolean"},
            "idempotency_key": {"type": "string"},
            "require_plan": {"type": "boolean"},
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
        )
    except PolicyUnavailable:
        return _refusal("POLICY_UNAVAILABLE", projection, caller, op or verb)
    except OperationRefused as exc:
        return _refusal(exc.code, projection, caller, op or verb, exc.details)
    except PermissionError:
        return _refusal("SCOPE_REQUIRED", projection, caller, op or verb)
    return _envelope(found, projection.registry)


def _misplaced_refusal(
    projection: MCPProjection,
    caller: Any,
    op: str | None,
    arguments: Mapping[str, Any],
    names: tuple[str, ...],
) -> dict[str, Any]:
    """Refuse op fields sent beside ``params`` and show the corrected call."""

    from arbora.api.invoke.refusal_fix import fix_details
    from arbora.api.mcp.examples import ExampleUnavailable

    selected = projection.registry.get(op) if op else None
    details: dict[str, Any] = {"misplaced": list(names)}
    if selected is not None:
        try:
            details.update(fix_details(selected, arguments, misplaced=names))
        except ExampleUnavailable:
            pass
    return _refusal("INVALID_ARGUMENT", projection, caller, op or "find", details)


def _candidate_list(
    projection: MCPProjection, resolution: Any, described: list[dict[str, Any]]
) -> dict[str, Any]:
    """List the resolver's candidates, in the order the ranking port gave, with examples.

    This only formats: it scores nothing and reorders nothing, and nothing ran (R092.3).
    """

    by_id = {item["op"]: item for item in described}
    rows = []
    for candidate in resolution.candidates:
        item = by_id.get(candidate.descriptor.id, {})
        rows.append(
            {
                "op": candidate.descriptor.id,
                "score": round(candidate.score, 4),
                "summary": candidate.descriptor.summary,
                "example": item.get("example"),
            }
        )
    return _envelope(
        {"resolved_op": None, "executed": False, "candidates": rows},
        projection.registry,
        meta={"why": resolution.why},
    )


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
        visible = await visible_ops(
            projection.registry, caller, projection.policy_gate, verb=verb
        )
    except PolicyUnavailable:
        return (
            "",
            arguments,
            None,
            _refusal("POLICY_UNAVAILABLE", projection, caller, verb),
        )
    candidates = [describe_op(item) for item in visible]
    resolution = await projection.resolver.resolve_async(
        verb, intent, candidates, scope_ref=scope_ref, params=arguments
    )
    if getattr(resolution, "ambiguous", False):
        ranked = _candidate_list(projection, resolution, candidates)
        return "", arguments, resolution, ranked
    resolved_op = resolution.op
    if not resolved_op:
        return "", arguments, None, _refusal("UNKNOWN_OP", projection, caller, verb)
    resolved_arguments = resolution.params
    if not resolution.missing_required:
        return resolved_op, resolved_arguments, resolution, None
    preview = _missing_required_preview(projection, resolved_op, resolution)
    return resolved_op, resolved_arguments, resolution, preview


def _plan_preview(
    op: str, outcome: Any, projection: MCPProjection, arguments: Mapping[str, Any]
) -> dict[str, Any]:
    """The plan details plus the exact resubmit call (ARBORA-FLEET-R092.4)."""
    plan = dict(outcome.details)
    selected = projection.registry.get(op)
    plan_ref = plan.get("plan_ref")
    if selected is not None and isinstance(plan_ref, str):
        plan["resubmit"] = resubmit_call(selected.verb.value, op, arguments, plan_ref)
    return plan


_FIX_CODES = frozenset({"SCOPE_REQUIRED", "PLAN_MISMATCH"})


def resubmit_call(
    verb: str, op: str, params: Mapping[str, Any], plan_ref: str
) -> dict[str, Any]:
    """The exact call that executes a previewed plan, ready to send unchanged."""
    return {
        "tool": verb,
        "arguments": {
            "op": op,
            "params": dict(params),
            "plan_ref": plan_ref,
            "execute": True,
        },
    }


async def _sealed_resubmit(
    projection: MCPProjection, caller: Any, op: str, plan_ref: str | None
) -> dict[str, Any] | None:
    """The resubmit of a still-sealed plan for the same call, else ``None``."""
    plans = getattr(projection.services, "plans", None)
    reader = getattr(plans, "get_console_plan", None)
    selected = projection.registry.get(op)
    if reader is None or selected is None or not plan_ref:
        return None
    sealed, refused = await reader(plan_ref, caller, projection.registry.digest)
    if refused is not None or not sealed or sealed.get("op") != op:
        return None
    return resubmit_call(selected.verb.value, op, sealed["params"], plan_ref)


async def _refusal_fix(
    projection: MCPProjection,
    caller: Any,
    op: str,
    outcome: Any,
    plan_ref: str | None,
) -> Any:
    """Add the example, and the sealed resubmit, to a scope or plan refusal."""
    from arbora.api.invoke.refusal_fix import fix_details
    from arbora.api.mcp.examples import ExampleUnavailable
    from arbora.security.operation_result import OpError

    selected = projection.registry.get(op)
    if selected is None or outcome.code not in _FIX_CODES:
        return outcome
    try:
        extra: dict[str, Any] = {"example": fix_details(selected, {})["example"]}
    except ExampleUnavailable:
        return outcome
    if outcome.code == "PLAN_MISMATCH":
        resubmit = await _sealed_resubmit(projection, caller, op, plan_ref)
        if resubmit is not None:
            extra["resubmit"] = resubmit
    return OpError(outcome.code, {**outcome.details, **extra}, outcome.source)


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

        outcome = await _refusal_fix(projection, caller, op, outcome, plan_ref)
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
        meta["plan"] = _plan_preview(op, outcome, projection, arguments)
    return _envelope(outcome.value, projection.registry, meta=meta)


def _intent_preview_only(selected: Any, resolution: Any, plan_ref: str | None) -> bool:
    """A write, act or manage intent that needs no plan still previews first."""

    from arbora.api.registry import Confirm, Effect

    if resolution is None or plan_ref is not None:
        return False
    if selected.verb.value not in PREVIEW_VERBS:
        return False
    return not (
        selected.confirm in (Confirm.PLAN, Confirm.CONSOLE)
        or selected.effect is Effect.WRITE
    )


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
        return _refusal("UNKNOWN_OP", projection, caller, op)
    if selected.verb.value != verb:
        return _refusal("VERB_MISMATCH", projection, caller, op)
    if _intent_preview_only(selected, resolution, plan_ref):
        return _envelope(
            {
                "preview": True,
                "op": op,
                "params": arguments,
                "spec": describe_op(selected),
                "resubmit": {
                    "tool": verb,
                    "arguments": {"op": op, "params": dict(arguments), "execute": True},
                },
            },
            projection.registry,
            meta={"resolved_op": op, "why": resolution.why},
        )
    if not execute:
        return _envelope(
            {
                "preview": True,
                "op": op,
                "params": arguments,
                "spec": describe_op(selected),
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
    misplaced: Mapping[str, Any] | None = None,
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
            misplaced=misplaced,
        )
        if isinstance(result, dict) and result.get("ok") is False:
            outcome["ok"] = False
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
    misplaced: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Route one verb without granting authority through a client hint."""

    caller, arguments, refusal = _authenticated_arguments(verb, projection, op, params)
    if refusal is not None:
        return refusal
    if misplaced:
        return _misplaced_refusal(projection, caller, op, arguments, tuple(misplaced))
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
        **misplaced: Any,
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
            misplaced=misplaced,
        )
        summary = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        return ToolResult(
            content=[TextContent(type="text", text=summary[:1000])],
            structured_content=payload,
        )

    return FunctionTool(
        name=name,
        description=VERB_DESCRIPTIONS[name],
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
        op: str | None = None,
        intent: str | None = None,
        params: dict[str, Any] | None = None,
        plan_ref: str | None = None,
        execute: bool = True,
        idempotency_key: str | None = None,
        require_plan: bool = False,
        **misplaced: Any,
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
            misplaced=misplaced,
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

    return (
        "Arbora exposes find, ask, why, write, act, manage and four fleet tools. "
        "Use find(intent='...') for ready-to-copy example calls, or "
        "arbora://registry for operation schemas. "
        f"registry_digest={projection.registry.digest}"
    )
