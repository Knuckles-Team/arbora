"""Served workstream operations (ARBORA-HARNESS-PLUGINS-R004).

One workstream joins the harness sessions of one principal on one workspace.
The record lives in the engine (``MEDULLA-IDENTITY-R723``): a ``Workstream``
node, one ``client_session`` node per harness session and an ``attachedTo``
edge between them. Arbora keeps no state and stores the workspace digest,
never the workspace root.
"""

from __future__ import annotations

import asyncio
import hashlib
import time
from collections.abc import Callable, Mapping
from enum import StrEnum
from types import MappingProxyType
from typing import Any, Protocol

import msgpack
from pydantic import Field

from arbora.api.errors import EngineRefusal
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import _common
from arbora.api.ops.engine_calls import decode, engine_send
from arbora.api.registry import Confirm, OpSpec, Verb

#: EG replays each write by its idempotency key, so the engine owns replay.
NATIVE_IDEMPOTENCY: Mapping[str, str] = MappingProxyType(
    {
        "workstream.attach": "medulla:CreateNodeIfAbsent/AddEdge",
        "workstream.checkpoint": "medulla:CompareAndSetNodeFields",
        "workstream.detach": "medulla:CompareAndSetNodeFields",
        "workstream.tools.record": "medulla:CompareAndSetNodeFields",
    }
)
READ_SCOPE = "workstream:read"
WRITE_SCOPE = "workstream:write"
#: The attach context is bounded so a hook can inject it directly.
CONTEXT_BYTES = 4096
#: The code-graph probe waits at most this long; a slow engine never blocks attach.
CODE_PROBE_TIMEOUT_MS = 300
#: The one line the first attach context carries when the caller's scope holds a
#: code graph (ARBORA-HARNESS-PLUGINS-R019.1): it names the code-intelligence
#: reads and stays within 160 bytes.
CODE_GRAPH_LINE = (
    "Code graph present: eg.query.CodeContext for callers and impact, "
    "eg.query.CodeNavigation for definitions, query.uql for search and paths."
)
_NAME = r"^[A-Za-z0-9][A-Za-z0-9_.:@-]{0,127}$"
_LAST = "last_checkpoint"
#: The session tool set of one workstream is bounded; the most recent entries stay.
MAX_TOOLS = 256
_TOOL_SET = "tool_set"
_DIGEST = r"^sha256:[0-9a-f]{64}$"


class AttachmentState(StrEnum):
    DETACHED = "detached"
    ATTACHED = "attached"


class AttachmentEvent(StrEnum):
    ATTACH = "attach"
    CHECKPOINT = "checkpoint"
    DETACH = "detach"


_S, _E = AttachmentState, AttachmentEvent
ATTACH_EDGES: Mapping[tuple[AttachmentState, AttachmentEvent], AttachmentState] = (
    MappingProxyType(
        {
            (_S.DETACHED, _E.ATTACH): _S.ATTACHED,
            (_S.ATTACHED, _E.CHECKPOINT): _S.ATTACHED,
            (_S.ATTACHED, _E.DETACH): _S.DETACHED,
        }
    )
)


class IllegalAttachTransition(RuntimeError):
    code = "ATTACH_TRANSITION_ILLEGAL"

    def __init__(self, state: AttachmentState, event: AttachmentEvent) -> None:
        super().__init__(f"{self.code}: {state} --{event}-->")


def transition(state: AttachmentState, event: AttachmentEvent) -> AttachmentState:
    target = ATTACH_EDGES.get((state, event))
    if target is None:
        raise IllegalAttachTransition(state, event)
    return target


def workspace_digest(principal: str, workspace_root: str) -> str:
    """SHA-256 of the principal and the reported root; the root is never stored."""
    return hashlib.sha256(f"{principal}\0{workspace_root}".encode()).hexdigest()


def workstream_key(tenant: str, principal: str, workspace_root: str) -> str:
    return f"workstream:{tenant}:{workspace_digest(principal, workspace_root)}"


def _session_id(tenant: str, session: str) -> str:
    return f"client_session:{tenant}:{session}"


class AttachParams(_common.Params):
    harness: str = Field(pattern=_NAME)
    harness_session_id: str = Field(pattern=_NAME)
    workspace_root: str = Field(min_length=1, max_length=1024)


class CheckpointParams(_common.Params):
    harness_session_id: str = Field(pattern=_NAME)
    workspace_root: str = Field(min_length=1, max_length=1024)
    summary: str = Field(min_length=1, max_length=2000)
    run_ids: list[str] = Field(default_factory=list, max_length=32)
    trigger: str = Field(default="manual", pattern=_NAME)


class ToolRef(_common.Params):
    server: str = Field(pattern=_NAME)
    tool: str = Field(pattern=_NAME)
    schema_digest: str = Field(pattern=_DIGEST)


class RecordToolsParams(_common.Params):
    harness_session_id: str = Field(pattern=_NAME)
    tools: list[ToolRef] = Field(min_length=1, max_length=64)


class DetachParams(_common.Params):
    harness_session_id: str = Field(pattern=_NAME)


class GetParams(_common.Params):
    workspace_root: str = Field(min_length=1, max_length=1024)


class ListParams(_common.Params):
    limit: int = Field(default=50, ge=1, le=200)
    cursor: str | None = Field(default=None, max_length=512)


class WorkstreamView(_common.Params):
    value: dict[str, Any]


def _not_found() -> OperationRefused:
    return OperationRefused("WORKSTREAM_NOT_FOUND", {})


def pack(value: Mapping[str, Any]) -> bytes:
    return msgpack.packb(dict(value), use_bin_type=True)


def workstream_props(blob: Any) -> dict[str, Any] | None:
    if blob is None:
        return None
    if isinstance(blob, Mapping):
        return dict(blob)
    if isinstance(blob, (bytes, bytearray, memoryview)):
        loaded = msgpack.unpackb(bytes(blob), raw=False)
        return loaded if isinstance(loaded, dict) else None
    return None


async def _node(context: Any, node_id: str) -> dict[str, Any] | None:
    rows = decode(
        await engine_send(context, "GetNodePropertiesBatch", {"node_ids": [node_id]})
    )
    for row in rows or ():
        if isinstance(row, (list, tuple)) and len(row) == 2 and row[0] == node_id:
            return workstream_props(row[1])
    return None


async def _owned_workstream(context: Any, key: str) -> dict[str, Any]:
    """The caller's own workstream; a foreign or absent one answers alike."""
    found = await _node(context, key)
    caller = context.caller
    if (
        found is None
        or found.get("tenant") != str(caller.tenant)
        or found.get("principal") != str(caller.principal)
    ):
        raise _not_found()
    return found


class ToolLoader(Protocol):
    """The door's dynamic loader: the current state of one connector tool for a caller."""

    def note_attached(self, caller: Any, harness_session_id: str) -> None:
        """Remember which harness session the caller attached, for recording."""

    def forget(self, caller: Any, harness_session_id: str) -> None:
        """Forget it when the session detaches."""

    async def resolve(
        self, context: Any, server: str, tool: str
    ) -> Mapping[str, str] | None:
        """``{"status": "ok", "schema_digest": ...}``, ``gone`` or ``denied``; ``None`` is gone."""


def _merge_tools(
    held: list[dict[str, Any]], new: list[Mapping[str, Any]], now: int
) -> list[dict[str, Any]]:
    """Add ``new`` as the most recent entries: one per (server, tool), at most 256."""
    fresh = {(t["server"], t["tool"]) for t in new}
    kept = [t for t in held if (t["server"], t["tool"]) not in fresh]
    added = [{**t, "loaded_at_ms": now} for t in new]
    return [*kept, *added][-MAX_TOOLS:]


def _tool_loader(context: Any, method: str, harness_session_id: str) -> None:
    """Tell the composed tool-set holder, when there is one, about this session."""
    loader: ToolLoader | None = getattr(context, "services", {}).get(
        "workstream_tool_loader"
    )
    if loader is not None:
        getattr(loader, method)(context.caller, harness_session_id)


async def _restored_tools(
    context: Any, workstream: Mapping[str, Any]
) -> dict[str, list[dict[str, Any]]]:
    """The recorded tool set as the caller may load it now (ARBORA-HARNESS-PLUGINS-R017.2).

    A changed schema digest answers the current one; a tool that is gone, or that
    the principal may no longer load, is dropped and named. Restoring never widens
    access: with no loader composed nothing is claimed loadable, so every entry is
    answered as recorded and nothing is preloaded.
    """
    held = list(workstream.get(_TOOL_SET) or ())
    loader: ToolLoader | None = getattr(context, "services", {}).get(
        "workstream_tool_loader"
    )
    if loader is None:
        return {"tools": held, "dropped": []}
    tools: list[dict[str, Any]] = []
    dropped: list[dict[str, Any]] = []
    for entry in held:
        now = await loader.resolve(context, entry["server"], entry["tool"])
        status = (now or {}).get("status", "gone")
        if now is not None and status == "ok":
            tools.append({**entry, "schema_digest": now["schema_digest"]})
        else:
            reason = "denied" if status == "denied" else "gone"
            dropped.append(
                {"server": entry["server"], "tool": entry["tool"], "reason": reason}
            )
    return {"tools": tools, "dropped": dropped}


def _clock_ms() -> int:
    return int(time.time() * 1000)


def _code_graph_entry(code_graph: str) -> dict[str, str]:
    """The code-graph entry of the attach context; present only with a line."""
    return {"code_graph": code_graph} if code_graph else {}


def _context_of(
    workstream: Mapping[str, Any], others: list[str], code_graph: str = ""
) -> dict[str, Any]:
    context = {
        _LAST: workstream.get(_LAST, ""),
        "open_run_ids": list(workstream.get("open_run_ids", ())),
        "attached_sessions": others,
    }
    context.update(_code_graph_entry(code_graph))
    text = repr(context)
    if len(text.encode()) > CONTEXT_BYTES:
        context[_LAST] = str(context[_LAST])[: max(0, CONTEXT_BYTES // 2)]
        context["attached_sessions"] = others[:16]
    return context


async def code_graph_line(context: Any) -> str:
    """The one line the first attach context carries when a code graph exists.

    The probe reads the served ``CodeNavigation`` with one item: a non-empty
    answer means the caller's scope holds an indexed symbol
    (ARBORA-HARNESS-PLUGINS-R019.1). A denial, a timeout or an engine without
    the method makes the probe return no line
    (ARBORA-HARNESS-PLUGINS-R019.2): the line is no oracle for what exists, and
    a failed read never blocks the attach. The error goes to the trace, never
    to the context.
    """
    request = {"action": "nav", "limit": 1}
    try:
        payload = await asyncio.wait_for(
            engine_send(context, "CodeNavigation", {"request": request}),
            CODE_PROBE_TIMEOUT_MS / 1000,
        )
    except (OperationRefused, EngineRefusal, TimeoutError):
        # An engine refusal, a denial or a timeout: the probe answers no line.
        return ""
    answer = decode(payload)
    items = answer.get("items") if isinstance(answer, Mapping) else None
    if isinstance(items, (list, tuple)) and items:
        return CODE_GRAPH_LINE
    return ""


async def handle_attach(
    context: Any,
    params: Mapping[str, Any],
    op: OpSpec,
    *,
    clock_ms: Callable[[], int] = _clock_ms,
) -> dict[str, Any]:
    caller = context.caller
    tenant, principal = str(caller.tenant), str(caller.principal)
    key = workstream_key(tenant, principal, params["workspace_root"])
    session = _session_id(tenant, params["harness_session_id"])
    existing = await _node(context, session)
    if existing is not None and existing.get("principal") != principal:
        raise _not_found()
    _tool_loader(context, "note_attached", params["harness_session_id"])
    state = AttachmentState(existing.get("state", "detached")) if existing else None
    now = clock_ms()
    workstream = await _node(context, key)
    if workstream is None:
        workstream = {
            "tenant": tenant,
            "principal": principal,
            "workspace_digest": key.rsplit(":", 1)[1],
            "opened_at_ms": now,
            "last_active_ms": now,
        }
        await engine_send(
            context,
            "CreateNodeIfAbsent",
            {
                "node_id": key,
                "properties_msgpack": pack({"labels": ["Workstream"], **workstream}),
            },
            idempotent=True,
        )
    if (
        existing is not None
        and state is AttachmentState.ATTACHED
        and existing.get("workstream") == key
    ):
        return {
            "value": {
                "workstream": key,
                "status": "already_attached",
                "context": {},
                **await _restored_tools(context, workstream),
            }
        }
    transition(state or AttachmentState.DETACHED, AttachmentEvent.ATTACH)
    session_props = {
        "principal": principal,
        "tenant": tenant,
        "state": AttachmentState.ATTACHED.value,
        "harness": params["harness"],
        "workstream": key,
        "attached_at_ms": now,
        "detached_at_ms": 0,
    }
    code_graph = ""
    if existing is None:
        # The first attach of a new harness session learns the code reads;
        # a failed probe never blocks the attach (ARBORA-HARNESS-PLUGINS-R019.2).
        code_graph = await code_graph_line(context)
        await engine_send(
            context,
            "CreateNodeIfAbsent",
            {
                "node_id": session,
                "properties_msgpack": pack(
                    {"labels": ["ClientSession"], **session_props}
                ),
            },
            idempotent=True,
        )
        await engine_send(
            context,
            "AddEdge",
            {
                "source_id": session,
                "target_id": key,
                "properties_msgpack": pack(
                    {"relationship": "attachedTo", "harness": params["harness"]}
                ),
            },
            idempotent=True,
        )
    else:
        await engine_send(
            context,
            "CompareAndSetNodeFields",
            {
                "node_id": session,
                "conditions_msgpack": pack({"state": existing.get("state")}),
                "updates_msgpack": pack(
                    {
                        k: session_props[k]
                        for k in (
                            "state",
                            "harness",
                            "attached_at_ms",
                            "detached_at_ms",
                        )
                    }
                ),
            },
        )
    others = [
        str(source)
        for source in decode(
            await engine_send(context, "GetPredecessors", {"node_id": key})
        )
        if source != session
    ]
    return {
        "value": {
            "workstream": key,
            "status": "attached",
            "context": _context_of(workstream, others, code_graph),
            **await _restored_tools(context, workstream),
        }
    }


async def handle_checkpoint(
    context: Any,
    params: Mapping[str, Any],
    op: OpSpec,
    *,
    clock_ms: Callable[[], int] = _clock_ms,
) -> dict[str, Any]:
    caller = context.caller
    tenant, principal = str(caller.tenant), str(caller.principal)
    key = workstream_key(tenant, principal, params["workspace_root"])
    session = await _node(context, _session_id(tenant, params["harness_session_id"]))
    if session is None or session.get("principal") != principal:
        raise _not_found()
    transition(
        AttachmentState(session.get("state", "detached")), AttachmentEvent.CHECKPOINT
    )
    workstream = await _owned_workstream(context, key)
    await engine_send(
        context,
        "CompareAndSetNodeFields",
        {
            "node_id": key,
            "conditions_msgpack": pack(
                {"last_active_ms": workstream.get("last_active_ms")}
            ),
            "updates_msgpack": pack(
                {
                    _LAST: params["summary"],
                    "open_run_ids": list(params.get("run_ids", ())),
                    "last_trigger": params.get("trigger", "manual"),
                    "last_active_ms": clock_ms(),
                }
            ),
        },
        idempotent=True,
    )
    return {"value": {"workstream": key, "status": "checkpointed"}}


async def handle_record_tools(
    context: Any,
    params: Mapping[str, Any],
    op: OpSpec,
    *,
    clock_ms: Callable[[], int] = _clock_ms,
) -> dict[str, Any]:
    """Add the tools a session loaded to its workstream's tool set (R017.1).

    A session that is not attached to a workstream records nothing.
    """
    caller = context.caller
    tenant, principal = str(caller.tenant), str(caller.principal)
    session = await _node(context, _session_id(tenant, params["harness_session_id"]))
    attached = (
        session is not None
        and session.get("principal") == principal
        and session.get("state") == AttachmentState.ATTACHED.value
    )
    if not attached or session is None:
        return {"value": {"status": "no_workstream", "recorded": 0}}
    key = str(session["workstream"])
    workstream = await _owned_workstream(context, key)
    now = clock_ms()
    merged = _merge_tools(
        list(workstream.get(_TOOL_SET) or ()),
        [ref if isinstance(ref, dict) else dict(ref) for ref in params["tools"]],
        now,
    )
    await engine_send(
        context,
        "CompareAndSetNodeFields",
        {
            "node_id": key,
            "conditions_msgpack": pack(
                {"last_active_ms": workstream.get("last_active_ms")}
            ),
            "updates_msgpack": pack({_TOOL_SET: merged, "last_active_ms": now}),
        },
        idempotent=True,
    )
    return {"value": {"status": "recorded", "recorded": len(merged)}}


async def handle_detach(
    context: Any,
    params: Mapping[str, Any],
    op: OpSpec,
    *,
    clock_ms: Callable[[], int] = _clock_ms,
) -> dict[str, Any]:
    caller = context.caller
    tenant, principal = str(caller.tenant), str(caller.principal)
    node_id = _session_id(tenant, params["harness_session_id"])
    session = await _node(context, node_id)
    if session is None or session.get("principal") != principal:
        raise _not_found()
    _tool_loader(context, "forget", params["harness_session_id"])
    if AttachmentState(session.get("state", "detached")) is AttachmentState.DETACHED:
        return {"value": {"status": "detached"}}
    transition(AttachmentState.ATTACHED, AttachmentEvent.DETACH)
    await engine_send(
        context,
        "CompareAndSetNodeFields",
        {
            "node_id": node_id,
            "conditions_msgpack": pack({"state": "attached"}),
            "updates_msgpack": pack(
                {"state": "detached", "detached_at_ms": clock_ms()}
            ),
        },
        idempotent=True,
    )
    return {"value": {"status": "detached"}}


def _view(key: str, node: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "workstream": key,
        "workspace_digest": node.get("workspace_digest"),
        "opened_at_ms": node.get("opened_at_ms"),
        "last_active_ms": node.get("last_active_ms"),
        _LAST: node.get(_LAST, ""),
    }


async def handle_get(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    caller = context.caller
    key = workstream_key(
        str(caller.tenant), str(caller.principal), params["workspace_root"]
    )
    return {"value": _view(key, await _owned_workstream(context, key))}


async def handle_list(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    caller = context.caller
    rows = decode(
        await engine_send(
            context,
            "GetNodesByLabel",
            {
                "label": "Workstream",
                "limit": params.get("limit", 50),
                "after": params.get("cursor"),
            },
        )
    )
    items: list[dict[str, Any]] = []
    last: str | None = None
    for row in rows or ():
        if not isinstance(row, (list, tuple)) or len(row) != 2:
            continue
        last = str(row[0])
        node = workstream_props(row[1])
        if (
            node is not None
            and node.get("tenant") == str(caller.tenant)
            and node.get("principal") == str(caller.principal)
        ):
            items.append(_view(str(row[0]), node))
    full = len(rows or ()) >= params.get("limit", 50)
    return {"value": {"workstreams": items, "next_cursor": last if full else None}}


def operations() -> tuple[OpSpec, ...]:
    writes = (
        (
            "workstream.attach",
            "Attach this harness session to the workstream",
            ("attach this session to my workstream",),
            AttachParams,
            handle_attach.__name__,
        ),
        (
            "workstream.checkpoint",
            "Record a handoff checkpoint on the workstream",
            ("checkpoint my workstream",),
            CheckpointParams,
            handle_checkpoint.__name__,
        ),
        (
            "workstream.tools.record",
            "Record the tools this session loaded on the workstream",
            ("remember the tools I loaded for the next session",),
            RecordToolsParams,
            handle_record_tools.__name__,
        ),
        (
            "workstream.detach",
            "Detach this harness session from the workstream",
            ("detach this session",),
            DetachParams,
            handle_detach.__name__,
        ),
    )
    built = [
        _common.build_write_op(
            verb=Verb.WRITE,
            op_id=op_id,
            summary=summary,
            examples=examples,
            params=params,
            result=WorkstreamView,
            handler=f"arbora.api.ops.workstreams.{handler}",
            scope=WRITE_SCOPE,
            confirm=Confirm.NONE,
        )
        for op_id, summary, examples, params, handler in writes
    ]
    built.append(
        _common.build_read_op(
            op_id="workstream.get",
            summary="Show one of my workstreams",
            examples=("show my workstream",),
            params=GetParams,
            result=WorkstreamView,
            handler="arbora.api.ops.workstreams.handle_get",
            scope=READ_SCOPE,
        )
    )
    built.append(
        _common.build_read_op(
            verb=Verb.FIND,
            op_id="workstream.list",
            summary="List my workstreams",
            examples=("list my workstreams",),
            params=ListParams,
            result=WorkstreamView,
            handler="arbora.api.ops.workstreams.handle_list",
            scope=READ_SCOPE,
        )
    )
    return tuple(built)


specs = operations

__all__ = [
    "ATTACH_EDGES",
    "AttachmentEvent",
    "AttachmentState",
    "IllegalAttachTransition",
    "NATIVE_IDEMPOTENCY",
    "code_graph_line",
    "handle_attach",
    "handle_checkpoint",
    "handle_detach",
    "handle_get",
    "handle_list",
    "handle_record_tools",
    "operations",
    "specs",
    "transition",
    "workspace_digest",
    "workstream_key",
]
