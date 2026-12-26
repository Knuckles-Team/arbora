#!/usr/bin/python
"""Knowledge Graph MCP Server — Thin wrapper over IntelligenceGraphEngine.

CONCEPT:MERISTEM-ECO.mcp.knowledge-graph-exposure — Knowledge Graph MCP Exposure

Exposes the internal Knowledge Graph as MCP tools for external agents
(Claude Code, Antigravity IDE, OpenCode, Devin) to query, search, and
ingest data into the shared unified KG.

Architecture:
    This module reuses the existing ``create_mcp_server()`` infrastructure
    from ``arbora.mcp_server.backing.server_factory`` — zero new abstractions.
    All tools delegate to ``IntelligenceGraphEngine`` methods that already
    exist in the 15-phase pipeline.

Security:
    - Read-only by default for external agents.
    - Write access requires ``kg:write`` scope via MCP auth.
    - Every write carries provenance: ``agent_id``, ``session_id``,
      ``workspace_path`` for multi-agent traceability.

Usage:
    # Start as stdio MCP server (default):
    arbora --transport stdio

    # Start as HTTP transport:
    arbora --transport streamable-http --host 127.0.0.1 --port 8004

Cross-IDE Discovery:
    Register the Arbora endpoint with the MCP client::

        {
          "mcpServers": {
            "arbora": {
              "command": "arbora",
              "args": ["--transport", "stdio"]
            }
          }
        }
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import re
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from functools import partial
from typing import TYPE_CHECKING, Any, cast

from arbora.api.domain.fleet.ranking import FLOOR_ONLY
from arbora.core.agent_names import FLEET_TOOLS
from arbora.core.environment import read_env
from arbora.core.run_bounds import RunBounds, configured
from arbora.core.settings import RuntimeConfig
from arbora.mcp_server.host_caches import HostCaches, ToolTable
from arbora.observability.state import SubsystemWindows
from arbora.security.anonymous import session_context
from arbora.security.forward_credential import (
    FORWARD_JWKS_PATH,
    ISSUER_JWKS_PATH,
    public_jwks,
)
from arbora.security.process_authority import ProcessAuthority
from arbora.version import __version__

if TYPE_CHECKING:
    # Bootstrap helpers are injected into this module's namespace at import time
    # (see BOOTSTRAP_EXPORTS below); these declarations make them visible to the
    # type checker only, so ``runtime.<helper>`` resolves for static analysis.
    from arbora.mcp_server.bootstrap import (
        _mint_process_session as _mint_process_session,
    )
    from arbora.mcp_server.bootstrap import (
        _release_readiness_authority as _release_readiness_authority,
    )
    from arbora.mcp_server.bootstrap import (
        _set_readiness_authority as _set_readiness_authority,
    )
    from arbora.mcp_server.bootstrap import (
        _start_engine_bootstrap as _start_engine_bootstrap,
    )
    from arbora.mcp_server.bootstrap import (
        _start_process_authority_supervisor as _start_process_authority_supervisor,
    )
    from arbora.mcp_server.bootstrap import (
        _stop_process_authority_supervisor as _stop_process_authority_supervisor,
    )

logger = logging.getLogger(__name__)


#: The served MCP projection ``register_mcp_tools`` binds at startup (ARBORA-OPS-R035.2).


def _build_dummy_request(path_params=None, json_body=None):
    from starlette.requests import Request

    scope: dict[str, Any] = {
        "type": "http",
        "path_params": path_params or {},
        "query_string": b"",
        "headers": [],
    }
    req = Request(scope)
    if json_body is not None:

        async def mock_json():
            return json_body

        # Intentional instance-level override of Request.json for this dummy/mock
        # request (there is no other way to fake a request body without a real ASGI
        # receive channel) — not a real Request whose .json() must stay bound.
        req.json = mock_json
    return req


_CALLER_AUTHORITY_FIELDS = frozenset({"_actor", "_roles", "_tenant"})


def _reject_caller_authority(kwargs: dict[str, Any]) -> None:
    """Reject legacy tool fields that attempted to self-assert authority."""
    if _CALLER_AUTHORITY_FIELDS.intersection(kwargs):
        raise PermissionError("Caller-supplied graph authority is forbidden")


class UnsupportedToolFieldError(ValueError):
    """U-74: a caller (generically the REST twin, which forwards the raw JSON
    body as kwargs with no schema validation) supplied a field the target
    tool's signature does not accept.

    ``POST /engine/tenants`` with ``{"action": "list", "connection":
    "default"}`` used to reach ``_engine_domain_tool(action, params_json,
    graph)`` as an unfiltered ``**body`` call, raise a raw ``TypeError:
    _engine_domain_tool() got an unexpected keyword argument 'connection'``,
    and surface as an opaque HTTP 500 — indistinguishable from a real server
    fault. This is a distinct exception type (rather than reusing the
    existing ``_missing_required`` ``ValueError``) so the generic REST
    endpoint factory below can map it to a deterministic 4xx instead of the
    default 500, without changing behavior for any other error class."""


def _validate_tool_kwargs_against_signature(
    tool_name: str, tool_func: Any, kwargs: dict
) -> None:
    """Fail closed on a field the tool's own signature does not declare,
    instead of forwarding it into the call and letting a bare ``TypeError``
    surface as an internal error (U-74). A tool that declares ``**kwargs`` is
    exempted — it explicitly accepts arbitrary fields."""
    import inspect

    try:
        parameters = inspect.signature(tool_func).parameters
    except (TypeError, ValueError):  # signature introspection
        # failing (e.g. a builtin/C-implemented callable with no inspectable
        # signature) is not this guard's problem to solve: this validation is
        # purely an ADDITIONAL fail-fast check layered in front of the real
        # call, so skipping it here only forgoes the nicer 4xx and falls back
        # to today's behavior (any real failure still surfaces normally from
        # the call itself, e.g. as the existing bare-TypeError-to-500 path).
        return
    if any(p.kind is inspect.Parameter.VAR_KEYWORD for p in parameters.values()):
        return
    unknown = sorted(set(kwargs) - set(parameters))
    if unknown:
        raise UnsupportedToolFieldError(
            f"Tool {tool_name!r} does not accept field(s): {', '.join(unknown)}."
        )


def _resolve_verified_scope_actor(session):
    """Resolve the ambient actor for `verified_tool_session_scope`, if any.

    Returns ``None`` when no actor is bound. Raises when a bound,
    authenticated actor disagrees with the session's own actor.
    """
    from arbora.security.actor_context import (
        IdentityRequiredError,
        current_actor,
    )

    try:
        actor = current_actor()
    except IdentityRequiredError:
        return None
    if actor is not None and actor != session.actor:
        raise PermissionError("Verified actor and GraphSession authority differ")
    return actor


@contextlib.contextmanager
def verified_tool_session_scope(authority: ProcessAuthority):
    """Scope one served tool call to middleware/process-minted authority.

    Identity, tenant, audience, and policy revision are validated before tool
    dispatch. The error surface deliberately omits principal, tenant, token,
    endpoint, and policy values.
    """
    from arbora.security.actor_context import use_actor
    from arbora.security.session import (
        current_session,
        use_session,
    )

    ambient = current_session()
    session = ambient or authority.session()
    if session is None:
        raise PermissionError("Verified GraphSession required")
    try:
        session_context(session)
    except PermissionError:
        raise PermissionError("Verified GraphSession authority is incomplete") from None

    actor = _resolve_verified_scope_actor(session)

    with contextlib.ExitStack() as stack:
        if ambient is None:
            stack.enter_context(use_session(session))
        if actor is None or actor != session.actor:
            stack.enter_context(use_actor(session.actor))
        yield session


async def _execute_tool(tools: ToolTable, tool_name: str, /, **kwargs) -> Any:
    tool_func = tools.get(tool_name)
    if not tool_func:
        raise ValueError(f"Tool {tool_name} not registered")

    import inspect

    _reject_caller_authority(kwargs)
    # U-74: fail closed on a field the tool's signature does not declare
    # (e.g. a caller reusing the query/write `connection` selector against a
    # lifecycle tool that is action-only) BEFORE invocation, rather than
    # forwarding it and letting a raw TypeError surface as an opaque 500.
    _validate_tool_kwargs_against_signature(tool_name, tool_func, kwargs)

    # Tool functions declare params as ``name: T = Field(default=...)``. When the tool is
    # invoked through FastMCP, the schema layer resolves those defaults. Calling the raw
    # function directly here (internal callers, the REST gateway, tests) does NOT — so any
    # omitted param would be bound to the raw ``FieldInfo`` object, later blowing up with
    # "'FieldInfo' object has no attribute 'replace'" / "not JSON serializable". Resolve
    # FieldInfo defaults for omitted params so direct invocation matches the MCP behavior.
    _missing_required: list[str] = []
    try:
        from pydantic.fields import FieldInfo
        from pydantic_core import PydanticUndefined

        for _name, _param in inspect.signature(tool_func).parameters.items():
            if _name in kwargs:
                continue
            _default = _param.default
            if isinstance(_default, FieldInfo):
                _resolved = _default.default
                if _resolved is not PydanticUndefined:
                    kwargs[_name] = _resolved
                elif (
                    _factory := getattr(_default, "default_factory", None)
                ) is not None:
                    kwargs[_name] = cast("Callable[[], Any]", _factory)()
                else:
                    # Required param (Field with no default) omitted: without this the
                    # raw FieldInfo would bind and later blow up deep in the tool with a
                    # cryptic "'FieldInfo' object has no attribute 'strip'". Fail loud
                    # with the actual missing-arg name instead.
                    _missing_required.append(_name)
    except Exception as exc:
        logger.warning("tool default resolution failed: %s", exc, exc_info=True)
    if _missing_required:
        raise ValueError(
            f"Tool {tool_name!r} missing required argument(s): "
            f"{', '.join(_missing_required)}."
        )

    import asyncio

    # Dispatch isolation (CONCEPT:MERISTEM-ECO.mcp.gateway-dispatch-isolation): most graph_*/
    # engine_* tools are SYNC and do blocking engine I/O. Running them inline blocks the ONE
    # gateway asyncio loop, so a single hung/misbehaving tool call (an uncompiled engine
    # surface, a bad action, a wedged backend) freezes the whole arbora child and
    # disconnects EVERY connected MCP client. Run sync tools on a worker thread and bound
    # every call with a timeout so a hung tool FAILS LOUD and frees the loop instead of taking
    # the gateway down. The timeout is > the delegation wall-clock so execute_agent isn't
    # killed. Threads propagate the current contextvars (actor/session) via to_thread.
    _TOOL_CALL_TIMEOUT_S = 320.0

    # Dispatch isolation (CONCEPT:MERISTEM-ECO.mcp.gateway-dispatch-isolation): most graph_*/
    # engine_* tools are SYNC and do blocking engine I/O. Running them inline blocks the ONE
    # gateway asyncio loop, so a single hung/misbehaving tool call (an uncompiled engine
    # surface, a bad action, a wedged backend) freezes the whole arbora child and
    # disconnects EVERY connected MCP client. Run sync tools on a worker thread and bound
    # every call with a timeout so a hung tool FAILS LOUD and frees the loop instead of taking
    # the gateway down. The timeout is > the delegation wall-clock so execute_agent isn't
    # killed. Threads propagate the current contextvars (actor/session) via to_thread.
    _TOOL_CALL_TIMEOUT_S = 320.0

    async def _run() -> Any:
        if inspect.iscoroutinefunction(tool_func):
            return await asyncio.wait_for(
                tool_func(**kwargs), timeout=_TOOL_CALL_TIMEOUT_S
            )
        return await asyncio.wait_for(
            asyncio.to_thread(tool_func, **kwargs), timeout=_TOOL_CALL_TIMEOUT_S
        )

    async def _guarded() -> Any:
        try:
            authority = tools.authority
            active_session = await _bootstrap._ensure_process_authority_current(
                authority
            )
            with verified_tool_session_scope(authority):
                # D-SNV-5: a dispatch may run for the whole _TOOL_CALL_TIMEOUT_S
                # window, but authority is otherwise checked only once, at entry.
                # authority_keepalive_scope gives a renewable (server-minted
                # process/client-credentials) session a background keepalive for
                # the dispatch's duration so a long delegation renews its own
                # authority instead of failing closed mid-flight — the SAME
                # primitive Orchestrator.execute_agent opens directly, so a
                # nested execute_agent call here (a tool that itself delegates)
                # does not start a second renewal loop. A caller-presented
                # bearer JWT has no credential_lease and is never proactively
                # renewed here — that would be forging authority the server
                # does not hold.
                async with _bootstrap.authority_keepalive_scope(
                    authority, active_session
                ):
                    return await _run()
        except TimeoutError:
            return {
                "error": (
                    f"tool {tool_name!r} exceeded the {_TOOL_CALL_TIMEOUT_S:.0f}s dispatch "
                    "timeout and was abandoned; the gateway stayed responsive (fail-loud "
                    "dispatch isolation)."
                ),
                "tool": tool_name,
                "degraded": True,
            }

    # CONCEPT:MERISTEM-ORCH.scheduling.resource-priority-edict — an MCP tool call is the
    # INTERACTIVE entry boundary (a live Claude / end-user request). Tag the whole
    # dispatch INTERACTIVE so its engine reads — including a delegation's RAG
    # context-compilation GetNodeProperties point-reads, which run on the ``to_thread``
    # worker that inherits this context — carry the top QoS class and claim the engine's
    # reserved read lane ahead of a saturating background-ingestion write storm. Tag ONLY
    # when the context is UNTAGGED: a re-entrant call from a delegated agent (ORCHESTRATION)
    # or a background task (BACKGROUND_INGESTION) keeps its own, lower class — never upgraded.
    from arbora.core.priority import (
        PriorityClass,
        current_priority,
        priority_scope,
    )

    if current_priority() is None:
        with priority_scope(PriorityClass.INTERACTIVE):
            return await _guarded()
    return await _guarded()


def discard_event(_event: dict[str, Any]) -> None:
    """The run-event sink of a native toolset built without a host record."""


def fleet_toolset(tools: ToolTable) -> Callable[[], Any]:
    """The factory of the fleet agent's native toolset over the host tool table."""
    return partial(
        build_native_arbora_toolset, list(FLEET_TOOLS), tools, toolset_id="arbora-fleet"
    )


def build_native_arbora_toolset(
    tool_names: list[str],
    tools: ToolTable,
    *,
    toolset_id: str,
    emit: Callable[[dict[str, Any]], None] = discard_event,
) -> Any:
    """Bind the served intent tools for one governed in-process delegation.

    Native delegation must not connect Arbora back to its own HTTP endpoint or
    call raw registered functions directly.  Each generated PydanticAI tool
    preserves the intent tool's schema and calls it as the verified caller of
    the run (:func:`_intent_dispatch`).  Any other name is refused: only the
    intent tools are offered.  The marker is consumed by the mandatory identity-policy
    wrapper before a specialist receives the toolset.
    """

    from pydantic_ai import Tool
    from pydantic_ai.toolsets.function import FunctionToolset

    if not tool_names or len(tool_names) != len(set(tool_names)):
        raise ValueError("native Arbora tool names must be non-empty and unique")
    if not toolset_id or len(toolset_id) > 128:
        raise ValueError("native Arbora toolset id is invalid")

    registered: list[tuple[str, Any]] = []
    for name in tool_names:
        if re.fullmatch(r"[a-z][a-z0-9_]{0,63}", name or "") is None:
            raise ValueError("native Arbora tool name is invalid")
        # Only a served intent verb is offered to a run (ARBORA-HOST-R047.3): the
        # internal action tools behind the gateway have no governed entry.
        function = tools.verbs.get(name)
        if function is None:
            raise RuntimeError("requested native Arbora tool is unavailable")
        registered.append((name, function))

    run_id = toolset_id[4:] if toolset_id.startswith("run-") else ""
    bound: list[Any] = []
    for name, function in registered:
        schema_source = Tool(function, name=name)

        dispatch = partial(
            _dispatched,
            name,
            function,
            run_id,
            configured(tools.authority.config),
            emit,
        )
        bound.append(
            Tool.from_schema(
                dispatch,
                name=name,
                description=schema_source.description,
                json_schema=schema_source.function_schema.json_schema,
                sequential=schema_source.sequential,
            )
        )

    return FunctionToolset(
        bound,
        id=toolset_id,
        metadata={"arbora_native": True},
    )


async def _dispatched(
    name: str,
    verb: Any,
    run_id: str,
    bounds: RunBounds,
    emit: Callable[[dict[str, Any]], None],
    /,
    **kwargs: Any,
) -> Any:
    return await _call_native_intent(name, verb, run_id, kwargs, emit, bounds=bounds)


#: The bounds of a run where no host has configured any.
_USUAL_BOUNDS = RunBounds()


async def _call_native_intent(
    name: str,
    verb: Any,
    run_id: str,
    kwargs: dict[str, Any],
    emit: Callable[[dict[str, Any]], None] = discard_event,
    *,
    bounds: RunBounds = _USUAL_BOUNDS,
) -> Any:
    """Call one served intent verb for an agent run and record the call.

    The verb resolves its caller from the run's verified session, exactly as
    for an MCP client. Each call is one ``tool_call`` RunEvent naming the op
    and, for ``fleet.call``, the connector tool. Without ``bounds`` the defaults of
    arbora hold for the wait at a connector that is not ready.
    """
    from arbora.core.bypass_answers import bypass_answers
    from arbora.mcp_server.patient_calls import require_ready, settled
    from arbora.mcp_server.step_approval import after_decision

    async def once(asked: Mapping[str, Any]) -> Any:
        return await _native_intent_answer(name, verb, run_id, dict(asked))

    with bypass_answers() as bypass_of:
        payload = await settled(once, kwargs, bounds)
    if run_id:
        _emit_native_intent_event(name, run_id, kwargs, payload, emit, bypass_of)

    async def approved(plan: Mapping[str, Any]) -> Any:
        """Send the plan that the person approved; it is a call of its own on the record."""
        sent = await once(plan)
        shown = {**dict(plan), "params": kwargs.get("params")}
        _emit_native_intent_event(name, run_id, shown, sent, emit)
        return sent

    payload = await after_decision(approved, kwargs, payload)
    require_ready(kwargs, payload)
    return payload


async def _native_intent_answer(
    name: str, verb: Any, run_id: str, kwargs: dict[str, Any]
) -> Any:
    """One try of the call, after the question whether the run may still act."""
    import uuid as _uuid

    from arbora.agent_runs import begin_run_effect
    from arbora.api.mcp.caller import use_request_ref
    from arbora.run_origin import native_call_origin_scope

    await begin_run_effect()
    with (
        use_request_ref(f"run:{run_id or '-'}:{_uuid.uuid4().hex}"),
        native_call_origin_scope(run_id),
    ):
        return await _intent_answer(name, verb, kwargs)


async def _intent_answer(name: str, verb: Any, kwargs: dict[str, Any]) -> Any:
    """What the verb answers. A fault is an answer too: one failed call ends no run.

    A run that was stopped or lost its right ends at :func:`require_run_effect`, which is
    asked before every call.
    """
    try:
        _reject_caller_authority(kwargs)
        return await verb(**kwargs)
    except Exception as fault:
        logger.warning("the tool %s failed in a run", name, exc_info=True)
        refused = isinstance(fault, PermissionError)
        code = {True: "POLICY_DENIED", False: "INTERNAL"}[refused]
        return {"ok": False, "error": {"code": code, "details": {"tool": name}}}


def _answered_question(kwargs: Mapping[str, Any]) -> str | None:
    """The approval item of the plan that a call sends back."""
    from arbora.api.invoke.plan import approval_id_for

    plan_ref = kwargs.get("plan_ref")
    return approval_id_for(plan_ref) if isinstance(plan_ref, str) and plan_ref else None


def _emit_native_intent_event(
    name: str,
    run_id: str,
    kwargs: dict[str, Any],
    payload: Any,
    emit: Callable[[dict[str, Any]], None] = discard_event,
    bypass_of: Sequence[str] = (),
) -> None:
    from arbora.core.call_ending import CallEnding, ending_of

    params = kwargs.get("params")
    params = params if isinstance(params, dict) else {}
    ending, question = ending_of(payload)
    error = payload.get("error") if isinstance(payload, dict) else None
    emit(
        {
            "type": "tool_call",
            "run_id": run_id,
            "tool_name": name,
            "op": kwargs.get("op") or "",
            "server": params.get("server") or "",
            "tool": params.get("tool") or "",
            "ok": ending is CallEnding.OK,
            "outcome": ending.value,
            "error": error.get("code") if isinstance(error, dict) else None,
            "approval_id": question,
            # The question whose approval this call uses (ARBORA-OPS-R867.23).
            "answers": _answered_question(kwargs),
            # Nobody was asked: the bypass of this person answered the question.
            "bypass_of": ", ".join(bypass_of),
            "at_ms": time.time_ns() // 1_000_000,
        }
    )


def safe_json_load(s: Any) -> Any:
    if hasattr(s, "model_dump"):
        return s.model_dump()
    if isinstance(s, str):
        try:
            return json.loads(s)
        except ValueError as exc:  # non-JSON string is a normal input, not a failure
            logger.debug(
                "safe_json_load: input is not JSON, returned as-is: %s",
                type(exc).__name__,
            )
    return s


from starlette.requests import Request
from starlette.responses import JSONResponse

from arbora.security.error_surface import public_error_payload


def _external_failure_payload(
    exc: BaseException, *, code: str = "operation_failed"
) -> dict[str, str]:
    """Return a correlation-safe public error without exception details.

    Driver and tool exceptions routinely embed credentials, endpoints, local
    paths, queries, or request payloads.  External surfaces receive only a
    stable code/message and an opaque correlation identifier.  The matching
    log entry deliberately records the exception *type* only.
    """

    return public_error_payload(exc, logger=logger, code=code)


def _external_error_response(
    exc: BaseException, *, status_code: int = 500, code: str = "operation_failed"
) -> JSONResponse:
    """Build the canonical exception-safe REST error response."""

    return JSONResponse(
        _external_failure_payload(exc, code=code), status_code=status_code
    )


# ── Canonical tool ⇄ REST parity map ────────────────────────────────────────


def _is_engine_dispatch_client_error(parsed: Any) -> bool:
    """U-74 (GOC-83-W05): does a parsed ``engine_<domain>`` dispatch result
    represent a CALLER-caused parameter mistake, rather than a real result or
    a genuine server-side/engine-side failure?

    ``engine_tools._dispatch`` is the ONE dispatcher every ``engine_<domain>``
    tool shares; it never raises for an unknown action name, an unknown/
    duplicate/wrong-type/missing parameter to the target EG method, or a
    malformed ``params_json`` — it catches all of those and returns a JSON
    STRING error payload instead, by design, so an MCP tool caller always gets
    data back (never an exception it has to unwrap). That is the right
    contract for the MCP surface, but the generic REST twin
    (:func:`_make_tool_endpoint`) unconditionally wrapped ANY such string in
    ``{"status": "success", ...}`` at HTTP 200 — a client-caused parameter
    mistake was indistinguishable, over REST, from a real result. This
    recognizes the two client-error shapes ``_dispatch`` emits (an unknown/
    non-callable action name — a bare ``error: str``; or an
    ``error.code == "invalid_request"`` structured payload from
    ``public_error_json`` — unknown/duplicate/wrong-type/missing parameter, or
    an undecodable ``params_json``), scoped ONLY to ``engine_*`` REST
    responses (checked by the caller) so no other tool's REST status-code
    contract changes. A ``dependency_unavailable`` (engine unreachable) or
    unclassified ``operation_failed`` payload is NOT a client mistake and is
    deliberately left at 200, matching prior behavior exactly.
    """
    if not isinstance(parsed, dict):
        return False
    error = parsed.get("error")
    if isinstance(error, str):
        # `_dispatch`'s two pre-call, action-name-level rejections: {"error":
        # "unknown action ...", "actions": [...]} / {"error": "engine_<domain>
        # has no callable action ..."} — both are a caller supplying an action
        # name the domain doesn't have, i.e. exactly as client-caused as an
        # unsupported top-level field.
        return True
    if isinstance(error, dict) and error.get("code") == "invalid_request":
        # `public_error_json(..., code="invalid_request")` — raised for an
        # undecodable `params_json`, or a `TypeError` from calling the target
        # EG method with an unknown/duplicate/wrong-type/missing argument.
        return True
    return False


def _make_tool_endpoint(tools: ToolTable, tool_name: str):
    """Build a thin REST handler that dispatches a JSON body to an MCP tool.

    Both the MCP tool surface and the REST surface funnel through
    :func:`_execute_tool` against the shared in-process engine, so a handler is
    just: parse body → execute tool → wrap result. This factory is the canonical
    adapter; per-tool endpoints below that need bespoke parsing keep their own
    definitions, but every tool in :data:`ACTION_TOOL_ROUTES` without one is
    served by this.
    """

    is_engine_domain_tool = tool_name.startswith("engine_")

    async def _handler(request: Request) -> JSONResponse:
        try:
            body = await request.json()
        except ValueError:
            body = {}
        try:
            res = await _execute_tool(tools, tool_name, **body)
            parsed = safe_json_load(res)
            # U-74 (GOC-83-W05): an `engine_<domain>` action-name or
            # parameter mistake never raises (see `_is_engine_dispatch_
            # client_error`'s docstring) — surface it as a deterministic 4xx
            # instead of an HTTP 200 that hides a caller-caused failure behind
            # `"status": "success"`. Scoped to `engine_*` tools only; every
            # other tool's REST status-code contract is unchanged.
            if is_engine_domain_tool and _is_engine_dispatch_client_error(parsed):
                return JSONResponse(
                    {"status": "failed", "result": parsed}, status_code=400
                )
            if (
                tool_name == "graph_sessions"
                and isinstance(parsed, dict)
                and isinstance(parsed.get("evidence"), dict)
                and parsed["evidence"].get("ready") is False
            ):
                # Fleet health/topology are supervisory evidence, not ordinary
                # session CRUD. Preserve the shared fail-closed HTTP signal
                # while returning the exact typed evidence body used by MCP.
                return JSONResponse(
                    {"status": "unavailable", "result": parsed}, status_code=503
                )
            return JSONResponse({"status": "success", "result": parsed})
        except UnsupportedToolFieldError as e:
            # U-74: a caller-supplied field the tool doesn't accept is a
            # client-side schema mismatch, not a server fault — deterministic
            # 4xx instead of the generic 500 every other exception maps to.
            return _external_error_response(e, status_code=400, code="invalid_request")
        except Exception as e:
            logger.warning("%s endpoint failed", tool_name, exc_info=True)
            return _external_error_response(e)

    _handler.__name__ = f"{tool_name}_endpoint"
    return _handler


# Default agent identity for provenance tracking
_AGENT_ID = read_env("AGENT_ID", f"mcp-client-{uuid.uuid4().hex}")
_SESSION_ID = read_env("SESSION_ID", uuid.uuid4().hex)


import arbora.mcp_server.bootstrap as _bootstrap

for _bootstrap_name in _bootstrap.BOOTSTRAP_EXPORTS:
    globals()[_bootstrap_name] = getattr(_bootstrap, _bootstrap_name)


#: The served intent surface (ARBORA-HOST-R024): every verb takes ``op``,
#: ``intent`` and ``params``.
SERVED_INSTRUCTIONS = (
    "Arbora MCP server. One tool contract: the intent tools find (discover), "
    "ask (read), why (explain), write, act (run) and manage (configure). Each "
    "takes op='<operation id>' with params={...}, or a natural-language "
    "intent='...' with op empty. find(intent='...') lists the matching "
    "operations with their params schema; find(op='<operation id>') returns "
    "one operation's spec. Engine methods are operations named "
    "'eg.<service>.<Method>', for example ask(op='eg.graph.GetNodesByLabel', "
    "params={'label': 'Agent', 'limit': 10}). write/act/manage preview first: "
    "resubmit with the returned plan_ref and execute=true. A call that only "
    "reads has no plan: call it without require_plan. The MCP fleet is "
    "reached the same way: find(intent='...') also returns fleet tools, and "
    "act(op='fleet.call', params={'server': ..., 'tool': ..., 'arguments': "
    "{...}}) calls one. ask(op='fleet.servers') lists every connected server "
    "and ask(op='fleet.tools', params={'server': ...}) pages its tools. "
    "Discover before concluding a capability is unavailable."
)

#: The engine-less backing surface's contract (no operation registry).
_LEGACY_INSTRUCTIONS = (
    "Arbora MCP server. One tool contract: the intent tools ask (read), "
    "find (discover), write, act (run), manage (configure, approve, load fleet "
    "servers) and why (explain). Each takes action='<tool>.<op>' + params, or "
    "a natural-language intent with action empty. find(action='describe') "
    "lists operations. write/act/manage preview first: resubmit the returned "
    "plan_ref with execute=true."
)


def _with_unsecured_banner(instructions: str, config: RuntimeConfig) -> str:
    """Name the unsecured loopback mode in the ``initialize`` reply (ARBORA-IDENTITY-R004.2)."""
    from arbora.security.anonymous import indicator

    banner = indicator(config).get("banner")
    return f"{banner} {instructions}" if banner else instructions


def _require_invocation(served: bool, invocation: Any) -> None:
    """The old action tools are internal: no process may serve them (R047)."""
    if served and invocation is None:
        raise ValueError("a served process needs its composed invocation")


def _build_server(
    bootstrap: bool = True,
    *,
    canonical_surface: bool = False,
    invocation: Any = None,
    host: Any = None,
):
    """Build the KG MCP server with all tools registered.

    Args:
        bootstrap: Whether this is a directly served process. The caller starts
            background engine bootstrap only after process identity is minted.
            The API gateway calls this with ``bootstrap=False`` (via
            :func:`ensure_tools_registered`) because it owns the engine/daemon
            lifecycle itself and only needs the host tool table populated so the
            centralized REST handlers can dispatch.
        canonical_surface: Register every condensed domain regardless of
            deployment toggles. This is reserved for catalog/gate construction;
            served processes continue to honor their configured toggles.
    """
    from arbora.mcp_server.backing.server_factory import create_mcp_server

    _require_invocation(bootstrap, invocation)
    if host is None:
        # A headless build (no served process) owns a context of its own.
        from arbora.mcp_server.host_context import build_host_context

        host = build_host_context()
    is_readonly = False

    def _check_readonly():
        if is_readonly:
            return json.dumps(
                {
                    "error": "Knowledge Graph is currently in READ-ONLY mode due to database lock contention. "
                    "Write operations and ingestion are disabled until the other process releases the lock."
                }
            )
        return None

    # In embedded mode (bootstrap=False, e.g. the API gateway populating
    # the host tool table) do NOT parse the host process's argv — pass an empty
    # command line so the factory uses defaults instead of choking on unrelated
    # flags (pytest/uvicorn args) with SystemExit.
    args, mcp, middlewares = create_mcp_server(
        name="arbora",
        version=__version__,
        instructions=_with_unsecured_banner(
            _LEGACY_INSTRUCTIONS if invocation is None else SERVED_INSTRUCTIONS,
            host.config,
        ),
        command_args=None if bootstrap else [],
        transport_choices=("stdio", "streamable-http"),
        keys=host.caches.jwks,
        delegation=host.delegation,
        metrics=host.observability.metrics,
        config=host.config,
        engine_provider=host.engine.served,
        process_session=host.authority.session,
        token_signer=host.authority.signer,
    )

    # Unauthenticated liveness + readiness for HTTP deployments (CONCEPT:MERISTEM-OS.deployment.liveness-vs-readiness-split).
    # Both dispatch into the ONE shared health-check core
    # (``observability.runtime_health.collect_health``) also used by the REST
    # gateway's ``/health``/``/health/ready`` and by ``graph_configure(action=
    # "health")`` — never a second implementation that can drift.
    #
    # ``/health`` is LIVENESS: it always answers 200 (this process itself is up
    # and answering requests) even when the body reports "unhealthy" — a
    # /health is a dependency-free, status-only liveness signal. The readiness
    # twin executes the truthful bounded collector on its reserved control lane,
    # but returns only ready/not_ready because both routes are intentionally
    # unauthenticated for kubelet. Detailed component data stays behind
    # graph_configure(action="health") and authenticated dashboard surfaces.
    @mcp.custom_route("/health", methods=["GET"])
    async def health_check(request: Request) -> JSONResponse:  # noqa: ARG001
        return JSONResponse({"status": "ok"}, headers={"Cache-Control": "no-store"})

    @mcp.custom_route("/health/subsystems", methods=["GET"])
    async def subsystems_check(request: Request) -> JSONResponse:  # noqa: ARG001
        # Engine, discovery and fleet each reported on its own (ARBORA-FLEET-R065).
        from arbora.fleet.server_registry import registry_faults
        from arbora.observability.subsystem_health import snapshot

        body = snapshot(host.observability.health.windows, registry_faults())
        return JSONResponse(
            body,
            status_code=200 if body["status"] == "ok" else 503,
            headers={"Cache-Control": "no-store"},
        )

    @mcp.custom_route("/health/ready", methods=["GET"])
    async def readiness_check(request: Request) -> JSONResponse:  # noqa: ARG001
        health = host.observability.health
        from arbora.fleet.server_registry import fleet_readiness
        from arbora.identity.ports import sign_in_readiness
        from arbora.observability.runtime_health import (
            approval_seed_state,
            collect_health_async,
            content_field,
            failing_checks,
            identity_readiness,
            is_overall_healthy,
            not_served_authorities,
            publications_field,
            readiness_reason,
            start_field,
        )

        report = await collect_health_async(health)
        ready = is_overall_healthy(report)
        body: dict[str, Any] = {"status": "ready" if ready else "not_ready"}
        failing = failing_checks(report)
        if failing:
            # Names and closed-vocabulary codes only: the route is
            # unauthenticated for kubelet.
            body["failing"] = failing
        # Derived from the process lease state (ARBORA-IDENTITY-R027.5); it is
        # reported while the lease is Degraded, Expired or Revoked, even
        # before a Degraded lease expires and the engine check fails.
        reason = readiness_reason(health)
        if reason is not None:
            body["reason"] = reason
        # ARBORA-OPS-R918.8.2: a refused seed reads ``retry``; it never passes silently.
        seed_state = approval_seed_state(report)
        if seed_state is not None:
            body["approval_seed"] = seed_state
        not_served = not_served_authorities(report)
        if not_served:
            # Names only: authorities this release does not serve (not applicable).
            body["not_served"] = not_served
        # Always reported, never gating (ARBORA-IDENTITY-R030.4.3, .8).
        body["identity"] = identity_readiness(health)
        # Reported, never gating (ARBORA-HOST-R051): arbora serves people while it
        # still publishes components of its own.
        body.update(publications_field(report) | start_field(report))
        body.update(content_field(report))
        catalog = host.caches.warmup.state()
        if catalog is not None:
            # Reported, never gating (ARBORA-FLEET-R078): arbora serves while
            # the catalog warms; requests that need it refuse retryably.
            body["catalog"] = {
                key: catalog[key]
                for key in ("status", "attempts", "last_error")
                if key in catalog
            }
        body.update(fleet_readiness())
        body.update(await sign_in_readiness(host.runs.identity_broker, host.config))
        return JSONResponse(
            body,
            status_code=200 if ready else 503,
            headers={"Cache-Control": "no-store"},
        )

    # ARD registry surface (CONCEPT:MERISTEM-ECO.mcp.eco-serves-two-ard/ECO-4.97) — the arbora twin of the
    # gateway routes in server/routers/ard.py. This is the container the deploy
    # mechanic restarts, so it must answer the well-known + search paths too. Both
    # delegate into the same ecosystem.ard_* core to stay in lockstep with the gateway.
    @mcp.custom_route("/.well-known/ai-catalog.json", methods=["GET"])
    async def ard_ai_catalog(request: Request) -> JSONResponse:  # noqa: ARG001
        from arbora.ecosystem.ard_registry import build_ai_catalog

        return JSONResponse(build_ai_catalog())

    @mcp.custom_route(FORWARD_JWKS_PATH, methods=["GET"])
    async def forward_jwks(request: Request) -> JSONResponse:  # noqa: ARG001
        # The verification keys of the audience-bound credentials arbora signs
        # for forwarded fleet calls (ARBORA-IDENTITY-R032.1); public by design.
        return JSONResponse(public_jwks(), headers={"Cache-Control": "max-age=300"})

    @mcp.custom_route(ISSUER_JWKS_PATH, methods=["GET"])
    async def issuer_jwks(_request: Request) -> JSONResponse:
        # What connectors check the tokens with that arbora signs for a person.
        from arbora.identity.ports import issuer_public_keys

        found = await asyncio.to_thread(issuer_public_keys)
        if found is None:
            return JSONResponse({"error": "ISSUER_KEY_UNAVAILABLE"}, status_code=503)
        return JSONResponse(found, headers={"Cache-Control": "max-age=60"})

    import time

    from arbora.api.ops.registry_factory import served_registry
    from arbora.fleet.agent_surface import deployed_surface, register_agent_surface

    register_agent_surface(
        mcp,
        deployed_surface(
            served_registry(),
            clock_ms=lambda: int(time.time() * 1000),
            catalog=host.fleet.catalog_reader,
        ),
    )

    @mcp.custom_route("/search", methods=["POST"])
    async def ard_search_route(request: Request) -> JSONResponse:
        from arbora.ecosystem.ard_federation import ArdFederationRelay

        try:
            body = await request.json()
        except Exception:
            logging.getLogger(__name__).debug(
                "malformed body ⇒ empty query, not a 500", exc_info=True
            )
            body = {}
        query = body.get("query") or {}
        text = str(query.get("text") or body.get("text") or "")
        types = ((query.get("filter") or {}).get("type")) or None
        page_size = int(body.get("pageSize") or 5)
        result = ArdFederationRelay().federated_search(
            text,
            types=types,
            page_size=page_size,
            mode=body.get("federationMode"),
            via=body.get("via") or [],
        )
        return JSONResponse(result)

    _register_graph_tool_surface(
        mcp,
        canonical=canonical_surface,
        invocation=invocation,
        host=host,
        anonymous=_anonymous_a2a(args, invocation, host.config),
    )

    host.caches.tools.mark_complete()
    return args, mcp, middlewares


async def _connect_anonymous_medulla(endpoint: Any) -> Any:
    """Connect the anonymous A2A read client over the endpoint's unix socket or TCP address."""
    from medulla import MedullaClient

    return await MedullaClient.connect(**endpoint.client_kwargs(), auth_mode="none")


def _anonymous_a2a_graph(invocation: Any) -> str:
    """The decision graph of the none-mode ``/a2a`` application, or ``""``.

    Its policy admits a loopback origin only, so a wide bind does not serve it.
    """
    from arbora.security.anonymous import enabled, wide_bind

    if not enabled() or wide_bind():
        return ""
    return getattr(invocation, "decision_graph", "")


def _anonymous_a2a(args: Any, invocation: Any, settings: RuntimeConfig) -> Any:
    """The provider of the none-mode anonymous ``/a2a`` application, or ``None``."""
    graph = _anonymous_a2a_graph(invocation)
    if not graph:
        return None
    from arbora import __version__
    from arbora.a2a.anonymous_host import anonymous_a2a_provider
    from arbora.mcp_server.composition import (
        parse_engine_endpoint,
        served_engine_address,
    )

    endpoint = parse_engine_endpoint(served_engine_address(settings))

    async def connect() -> Any:
        return await _connect_anonymous_medulla(endpoint)

    host, port = getattr(args, "host", "127.0.0.1"), int(getattr(args, "port", 8000))
    return anonymous_a2a_provider(
        origin=f"http://{host}:{port}",
        graph=graph,
        # The policy revision is a bare token: a dotted release version is not one.
        revision=__version__.replace(".", "-"),
        connect=connect,
        config=settings,
    )


def _register_graph_tool_surface(
    mcp: Any,
    *,
    host: Any,
    canonical: bool = False,
    invocation: Any = None,
    anonymous: Any = None,
) -> None:
    """Mount arbora's one MCP tool contract.

    meristem owns the contract (``register_arbora_surface``): the
    intent tools are served on ``mcp`` and route ``action`` + ``params`` to
    the action-routed ``graph_*``/``engine_*`` operations registered on a
    private backing server. arbora's own operations — browser control, A2A
    and the RLM control plane — register on that same backing server and
    are reached through ``act``. Every operation
    dispatches through meristem's ``_execute_tool`` core, and this
    process's host tool table mirrors the same functions so the REST
    gateway reaches exactly what the intent tools route to.
    """

    from arbora.a2a.mcp import register_a2a_tools
    from arbora.browser_control.mcp import register_browser_control_tools
    from arbora.fleet.gated_model import model_resolver
    from arbora.host_bindings import mount_sdk_a2a
    from arbora.mcp_server.backing.arbora_surface import register_arbora_surface
    from arbora.mcp_server.harness_ports import bound_service

    if invocation is not None:
        from arbora.mcp_server.hosted_invocation import HostedInvocation

        if not isinstance(invocation, HostedInvocation):
            raise TypeError("admitted hosted invocation is required")
        # ARBORA-HOST-R024: Arbora serves its own intent surface over the
        # shared operation registry and invocation pipeline, so every served
        # operation (``eg.*`` included) is discoverable and callable through
        # find/ask/act. The backing server still holds host tools reached by
        # the harness and the REST twins.
        backing = register_arbora_surface(
            mcp,
            action_policies=host.policy.action_policies,
            engine_provider=host.engine.served,
            caches=host.caches,
            health=host.observability.health,
            config=host.config,
            canonical=canonical,
            intent_tools=False,
        )
        _register_served_intent_surface(
            mcp,
            invocation,
            host.authority,
            host.observability.health.windows,
            host.caches.tools,
            ranking=host.fleet.ranking,
        )
        invocation.mount_on_mcp(mcp)
    else:
        backing = register_arbora_surface(
            mcp,
            action_policies=host.policy.action_policies,
            engine_provider=host.engine.served,
            caches=host.caches,
            health=host.observability.health,
            config=host.config,
            canonical=canonical,
        )
    register_browser_control_tools(backing, host.caches.tools, host.browser)
    from arbora.mcp_server.agent_control import register_graph_rlm

    def _rlm_client_for_session(session: Any) -> Any:
        # The engine pool resolves on first use (R029.2): the RLM run needs the
        # live graph_compute of the session's own graph, and the pool exists by
        # the time any verified call arrives.
        return (
            host.engine.served()
            .graph_compute.for_graph(str(session.graph))
            .async_client
        )

    register_graph_rlm(
        backing,
        host.caches.tools,
        client_for_session=_rlm_client_for_session,
        origins=host.runs.origins,
        run_port=host.runs.run_port,
    )
    if invocation is None:
        rpc_handler = register_a2a_tools(
            mcp,
            service=host.runs.a2a,
            tools=backing,
            tool_table=host.caches.tools,
            keys=host.caches.jwks,
        )
    else:
        rpc_handler = register_a2a_tools(
            mcp,
            service=host.runs.a2a,
            tools=backing,
            tool_table=host.caches.tools,
            anonymous=anonymous,
            keys=host.caches.jwks,
            operation_services=invocation.services,
            operation_authenticator=invocation.authenticator,
            task_plan_config=invocation.task_plan_config,
            hosted_invocation=invocation if invocation.task_plan_config else None,
            approval_chain=invocation.approval_chain,
        )
        from arbora.api.domain.a2a.team import bind_team_coordination

        # ARBORA-OPS-R877: admission writes team records and applies the decision.
        bind_team_coordination(
            host.runs.a2a.authority,
            invocation.engine_send,
            graph=invocation.decision_graph,
            feature_schema=invocation.decision_feature_schema,
            principal=invocation.decision_principal,
        )
        from arbora.mcp_server.template_connector import require_agent_connector

        # ARBORA-OPS-R872: without a sender every agent run is refused.
        host.runs.a2a.authority.agents.bind(
            invocation.engine_send,
            invocation.decision_principal,
            invocation.agents_missing,
            require_agent_connector,
        )
        from arbora.mcp_server.usecase_workflows import choice_of_agents

        # ARBORA-A2A-R045: a request without a name gets the agents that the engine chose.
        host.runs.a2a.authority.choice = choice_of_agents(invocation)
        from arbora.a2a.run_questions import bind_questions

        bind_questions(host.runs.a2a.authority, invocation.services)
        from arbora.a2a.held_output_source import bind_held_output

        # ARBORA-A2A-R022.1: a finished run's reply becomes a held output.
        bind_held_output(host.runs.a2a.authority, invocation)
    services = getattr(invocation, "services", None)
    mount_sdk_a2a(
        mcp,
        host.caches.tools,
        build_toolset=fleet_toolset(host.caches.tools),
        engine_provider=host.engine.served,
        resolve_model=model_resolver(partial(bound_service, services), host.config),
        stream_handler=rpc_handler,
        keys=host.caches.jwks,
        fork_port=getattr(invocation, "fork_port", None),
    )


def _served_caller_session(authority: ProcessAuthority) -> Any:
    """The request's verified session, else the stdio process session.

    The authority's session is bound only on the stdio transport, so a network
    request without its own verified session resolves no caller.
    """
    from arbora.security.session import current_session

    return current_session() or authority.session()


def _served_credential_kind(authority: ProcessAuthority) -> str:
    from arbora.security.anonymous import admitted_actor
    from arbora.security.session import current_session

    session = current_session() or authority.session()
    if session is not None and admitted_actor(session.actor):
        return "none"
    return "bearer" if current_session() is not None else "process"


def _register_served_intent_surface(
    mcp: Any,
    invocation: Any,
    authority: ProcessAuthority,
    windows: SubsystemWindows,
    tools: ToolTable,
    *,
    ranking: Any = FLOOR_ONLY,
) -> Any:
    """Register the six-tool intent surface over ``invocation``'s services.

    The native verb twins bind into ``tools``, the host's tool table.
    """
    from arbora.api.invoke.pipeline import invoke
    from arbora.api.mcp.caller import VerifiedMCPCaller
    from arbora.api.mcp.resolve import IntentResolver
    from arbora.mcp_server.serving import register_intent_surface

    services = invocation.services
    caller = VerifiedMCPCaller(
        session_for_request=lambda: _served_caller_session(authority),
        credential_kind_for_request=lambda: _served_credential_kind(authority),
    )
    projection = register_intent_surface(
        mcp,
        registry=services.registry,
        services=services,
        resolver=IntentResolver(ranking=ranking),
        caller_for_request=caller.caller_for_request,
        policy_gate=services.policy_gate,
        invoke=invoke,
        fleet_search=getattr(
            services.runtime.bindings.get("fleet_gateway"), "fleet_search", None
        ),
        fleet_catalog=getattr(
            services.runtime.bindings.get("fleet_gateway"), "fleet_catalog", None
        ),
        windows=windows,
        tools=tools,
    )
    tools.bind_projection(projection)
    return projection


def _attach_headless_fleet_loader(
    mcp: Any, fleet: Any, authority: ProcessAuthority
) -> None:
    """Attach the fleet loader (MERISTEM-CONTROL-R031) to a headless build.

    The served process attaches the fleet in :mod:`arbora.mcp_server.server`;
    a gateway-only process reaches the tools only through
    :func:`ensure_tools_registered`, so without this every ``find``/``act``
    fleet call through the host tool table raised "No fleet multiplexer is
    attached". When attach fails, nothing is attached and a class-name-only
    cause is recorded on ``mcp`` for ``intent_tools._fleet_mux`` to raise; the
    full exception is logged server-side.
    """
    from arbora.api.domain.fleet.catalog_reader import DeferredFleetCatalogReader
    from arbora.fleet.fleet_loader import attach_fleet_loader

    try:
        attach_fleet_loader(
            mcp,
            catalog_reader=DeferredFleetCatalogReader(),
            fleet=fleet,
            authority_scope=partial(verified_tool_session_scope, authority),
            signer=authority.signer,
        )
    except Exception as exc:  # cause recorded verbatim below, never swallowed
        mcp._fleet_mux_unavailable_reason = (
            f"fleet loader attach failed in this headless build ({type(exc).__name__})"
        )
        logger.warning(
            "ensure_tools_registered: fleet loader attach failed in this headless build (%s)",
            type(exc).__name__,
            exc_info=True,
        )


def ensure_tools_registered(caches: HostCaches) -> None:
    """Idempotently register all ``graph_*`` tools into ``caches.tools``.

    The centralized REST handlers (and the API gateway that mounts them via
    :func:`_mount_rest_routes`) dispatch through the host tool table using
    :func:`_execute_tool`. Building the MCP server populates that dict as a side
    effect; we discard the throwaway FastMCP instance and skip the engine
    bootstrap (``bootstrap=False``) because the gateway owns the engine/daemon
    lifecycle and the handlers resolve the engine lazily through the host.
    The throwaway ``mcp`` also gets the fleet loader
    (:func:`_attach_headless_fleet_loader`).
    """
    if caches.tools.is_complete():
        return
    from arbora.mcp_server.host_context import compose_host_context_over
    from arbora.mcp_server.served_engine import EngineHandles

    # A headless build (no served process) owns a context of its own.
    host = compose_host_context_over(
        EngineHandles(
            process_session=caches.tools.authority.session,
            door_session=caches.tools.authority.door_session,
            config=caches.tools.authority.config,
        ),
        caches,
    )
    _args, mcp, _middlewares = _build_server(bootstrap=False, host=host)
    _attach_headless_fleet_loader(mcp, host.fleet, host.authority)
