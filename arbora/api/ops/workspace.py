"""The served ``workspace.*`` operations (ARBORA-OPS-R946.1, .2, .3, .4 and .6).

Arbora serves the typed operations; the workspace host runs the work (``contracts/
workspace-host.md``). Each handler resolves the workspace in the caller's tenant
(:func:`resolve_workspace`), checks exec rights for an exec operation, validates its
parameters, calls the host through the port of :mod:`arbora.api.ops.workspace_host` and
checks the answer against its closed model. Arbora decides nothing about files, processes
or trust. Every refusal code is an entry of the shared registry
``SCION-CONNECTOR-CONTROL-R025.10``.

There is no default write floor: each operation names its own effect, confirmation,
idempotency, audit class and scope in :data:`DEFINITIONS`.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType
from typing import Any

from pydantic import BaseModel, ValidationError

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.invoke.steps import AnonymousCaller
from arbora.api.ops import workspace_models as m
from arbora.api.ops._common import build_op
from arbora.api.ops.workspace_channels import (
    EXEC_KINDS,
    KIND_SCOPES,
    ChannelBroker,
    ChannelRelay,
    SdkChannelRelay,
    default_broker,
)
from arbora.api.ops.workspace_exec import (
    EXEC_SCOPE,
    require_exec_rights,
    write_terminal_receipts,
)
from arbora.api.ops.workspace_files import ROOT_VARIANTS
from arbora.api.ops.workspace_host import tool_name, workspace_host
from arbora.api.registry import AuditClass, Confirm, Effect, Idempotency, OpSpec, Verb

READ_SCOPE = "workspace:read"
WRITE_SCOPE = "workspace:write"
HANDLER = "arbora.api.ops.workspace.handle_workspace_op"
DEMO_OP = "workspace.demo.get"
CHANNEL_OP = "workspace.channel.open"


class Group(StrEnum):
    READ = "read"
    WRITE = "write"
    DESTRUCTIVE = "destructive"
    EXEC = "exec"


@dataclass(frozen=True, slots=True)
class Definition:
    op_id: str
    group: Group
    params: type[BaseModel]
    summary: str
    example: str
    result: type[BaseModel] = m.OpenRecord
    #: A write whose audit class is the identity chain although the group says event.
    chained: bool = False
    #: Extra scopes the operation needs beside its group's scope.
    extra_scopes: frozenset[str] = frozenset()


def _d(
    op_id: str,
    group: Group,
    params: type[BaseModel],
    summary: str,
    example: str,
    **kw: Any,
) -> Definition:
    return Definition(op_id, group, params, summary, example, **kw)


R, W, D, X = Group.READ, Group.WRITE, Group.DESTRUCTIVE, Group.EXEC
DEFINITIONS: tuple[Definition, ...] = (
    _d(
        "workspace.list",
        R,
        m.WorkspaceListParams,
        "List the caller's workspaces",
        "list my workspaces",
        result=m.WorkspacePage,
    ),
    _d(
        "workspace.get",
        R,
        m.WorkspaceRef,
        "Read one workspace",
        "show this workspace",
        result=m.Workspace,
    ),
    _d(
        "workspace.capabilities.get",
        R,
        m.WorkspaceRef,
        "Read what one workspace host supports",
        "what does my workspace support",
        result=m.WorkspaceCapabilities,
    ),
    _d(
        "workspace.files.list",
        R,
        m.FilesListParams,
        "List the files of a directory",
        "list the files of a workspace directory",
        result=m.FilePage,
    ),
    _d(
        "workspace.files.stat",
        R,
        m.FilesStatParams,
        "Describe one file",
        "stat a workspace file",
        result=m.FileEntry,
    ),
    _d(
        "workspace.files.read",
        R,
        m.FilesReadParams,
        "Read one file",
        "read a workspace file",
        result=m.FileRead,
    ),
    _d(
        "workspace.search.text",
        R,
        m.SearchParams,
        "Search the text of a workspace",
        "search the workspace for text",
    ),
    _d(
        "workspace.tasks.list",
        R,
        m.WorkspaceRef,
        "List the tasks of a workspace",
        "list the workspace tasks",
    ),
    _d("workspace.tasks.get", R, m.TaskRefParams, "Read one task", "show this task"),
    _d(
        "workspace.checks.list",
        R,
        m.WorkspaceRef,
        "List the check runs of a workspace",
        "list the workspace checks",
    ),
    _d(
        "workspace.ports.list",
        R,
        m.WorkspaceRef,
        "List the forwarded ports",
        "list the forwarded ports",
    ),
    _d(
        "workspace.trust.get",
        R,
        m.WorkspaceRef,
        "Read the trust state of a workspace",
        "is this workspace trusted",
    ),
    _d(
        "workspace.vcs.status",
        R,
        m.VcsPathsParams,
        "Read the version control status",
        "show the workspace status",
    ),
    _d(
        "workspace.vcs.diff",
        R,
        m.VcsPathsParams,
        "Read the version control diff",
        "show the workspace diff",
    ),
    _d(
        "workspace.changeset.list",
        R,
        m.ChangesetListParams,
        "List the caller's pending drafts",
        "list my pending drafts",
        result=m.DraftPage,
    ),
    _d(
        "workspace.changeset.get",
        R,
        m.ChangesetRefParams,
        "Read one draft and its hunks",
        "show this draft",
    ),
    _d(
        "workspace.changeset.impact",
        R,
        m.ChangesetImpactParams,
        "Preview the impact of a draft",
        "what does this draft affect",
    ),
    _d(
        DEMO_OP,
        R,
        m.NoParams,
        "Read the demo workspace",
        "show the demo workspace",
        result=m.Workspace,
    ),
    _d(
        "workspace.open",
        W,
        m.WorkspaceOpenParams,
        "Open a workspace",
        "open a workspace",
        result=m.Workspace,
    ),
    _d(
        "workspace.close",
        W,
        m.WorkspaceRef,
        "Close a workspace",
        "close this workspace",
        result=m.Workspace,
    ),
    _d(
        "workspace.files.write",
        W,
        m.FilesWriteParams,
        "Write one file",
        "write a workspace file",
        result=m.FileWriteResult,
    ),
    _d(
        "workspace.files.create",
        W,
        m.FilesCreateParams,
        "Create a file or directory",
        "create a workspace file",
        result=m.FileEntry,
    ),
    _d(
        "workspace.files.rename",
        W,
        m.FilesRenameParams,
        "Rename a file",
        "rename a workspace file",
        result=m.FileEntry,
    ),
    _d(
        "workspace.vcs.stage",
        W,
        m.VcsStageParams,
        "Stage paths or hunks",
        "stage these changes",
    ),
    _d(
        "workspace.vcs.unstage",
        W,
        m.VcsStageParams,
        "Unstage paths or hunks",
        "unstage these changes",
    ),
    _d("workspace.vcs.branch", W, m.VcsRefParams, "Create a branch", "create a branch"),
    _d("workspace.vcs.switch", W, m.VcsRefParams, "Switch branch", "switch branch"),
    _d(
        "workspace.changeset.propose",
        W,
        m.ChangesetProposeParams,
        "Submit a draft changeset",
        "propose this changeset",
    ),
    _d(
        "workspace.changeset.discard",
        W,
        m.ChangesetRefParams,
        "Discard a draft",
        "discard this draft",
    ),
    _d(
        "workspace.trust.set",
        W,
        m.TrustSetParams,
        "Set the trust state of a workspace",
        "trust this workspace",
        chained=True,
    ),
    _d(
        "workspace.files.delete",
        D,
        m.FilesPathParams,
        "Delete one file",
        "delete a workspace file",
        result=m.OpenRecord,
    ),
    _d(
        "workspace.vcs.commit",
        D,
        m.VcsCommitParams,
        "Commit the staged changes",
        "commit the staged changes",
    ),
    _d("workspace.vcs.push", D, m.VcsPushParams, "Push a branch", "push this branch"),
    _d(
        "workspace.changeset.accept_hunks",
        D,
        m.AcceptHunksParams,
        "Accept hunks of a draft into a changeset",
        "accept these hunks",
        extra_scopes=frozenset({"blob:write", "graph:write"}),
    ),
    _d("workspace.tasks.run", X, m.TasksRunParams, "Run one task", "run this task"),
    _d(
        "workspace.tasks.cancel",
        X,
        m.TasksCancelParams,
        "Cancel a task run",
        "cancel this task run",
    ),
    _d(
        "workspace.ports.forward",
        X,
        m.PortParams,
        "Forward a port",
        "forward this port",
    ),
    _d(
        "workspace.ports.unforward",
        X,
        m.PortParams,
        "Stop forwarding a port",
        "stop forwarding this port",
    ),
    _d(
        CHANNEL_OP,
        X,
        m.ChannelOpenParams,
        "Admit one workspace channel",
        "open a workspace terminal",
        result=m.ChannelOpen,
    ),
)
BY_ID: Mapping[str, Definition] = MappingProxyType({d.op_id: d for d in DEFINITIONS})

#: The replay owner of every write that no plan gate settles (``ARBORA-OPS-R009.10``).
NATIVE_IDEMPOTENCY: Mapping[str, str] = MappingProxyType(
    {
        d.op_id: "channel-ticket"
        if d.op_id == CHANNEL_OP
        else "workspace-host:idempotency_key"
        for d in DEFINITIONS
        if d.group in (Group.WRITE, Group.EXEC)
    }
)


def _spec(d: Definition) -> OpSpec:
    # The channel opens with the lowest scope; its kind decides the real one in the handler.
    scope = {Group.READ: READ_SCOPE, Group.EXEC: EXEC_SCOPE}.get(d.group, WRITE_SCOPE)
    if d.op_id == CHANNEL_OP:
        scope = READ_SCOPE
    effect = {
        Group.READ: Effect.READ,
        Group.DESTRUCTIVE: Effect.DESTRUCTIVE,
    }.get(d.group, Effect.WRITE)
    write = d.group is not Group.READ
    chained = d.group in (Group.DESTRUCTIVE, Group.EXEC) or d.chained
    return build_op(
        op_id=d.op_id,
        summary=d.summary,
        examples=(d.example,),
        params=d.params,
        result=m.ValueResult,
        handler=HANDLER,
        scope=scope,
        verb={Group.READ: Verb.ASK, Group.WRITE: Verb.WRITE}.get(d.group, Verb.ACT),
        effect=effect,
        confirm=Confirm.PLAN if d.group is Group.DESTRUCTIVE else Confirm.NONE,
        idempotency=Idempotency.KEY_REQUIRED if write else Idempotency.NONE,
        audit=(
            AuditClass.NONE
            if not write
            else AuditClass.IDENTITY_CHAIN
            if chained
            else AuditClass.EVENT
        ),
    ).model_copy(update={"scopes": frozenset({scope}) | d.extra_scopes})


def operations() -> tuple[OpSpec, ...]:
    return tuple(_spec(d) for d in DEFINITIONS)


specs = operations


# ---- resolution (ARBORA-OPS-R946.4) -----------------------------------------------------


def _is_anonymous(caller: Any) -> bool:
    return (
        isinstance(caller, AnonymousCaller)
        or getattr(caller, "principal_kind", "") == "anonymous"
    )


async def resolve_workspace(context: Any, workspace_id: str | None, op: OpSpec) -> None:
    """Every handler calls this first, before any host call that touches a workspace.

    An anonymous caller reaches only ``workspace.demo.get`` and the reads of the demo
    workspace; every write, exec operation and channel open refuses
    ``WORKSPACE_ANONYMOUS_REFUSED`` with no host call. A verified caller needs a tenant. The
    host answers for one tenant; another tenant's id answers ``WORKSPACE_NOT_FOUND``,
    identical to a missing id.
    """
    caller = context.caller
    if _is_anonymous(caller):
        if op.id == DEMO_OP:
            return
        if op.effect is Effect.READ and workspace_id is not None:
            demo = await workspace_host(context).call(tool_name(DEMO_OP), {})
            if demo.get("workspace_id") == workspace_id:
                return
        raise OperationRefused("WORKSPACE_ANONYMOUS_REFUSED")
    if not getattr(caller, "tenant", ""):
        raise OperationRefused("WORKSPACE_FORBIDDEN")


# ---- host calls -------------------------------------------------------------------------


def _checked(model: type[BaseModel], answer: Mapping[str, Any]) -> dict[str, Any]:
    try:
        return model.model_validate(answer).model_dump(mode="json")
    except ValidationError:
        raise OperationRefused("RECORD_INVALID") from None


def _host_arguments(
    context: Any, d: Definition, params: Mapping[str, Any]
) -> dict[str, Any]:
    arguments = {k: v for k, v in params.items() if v is not None}
    if "content_base64" in arguments:
        arguments["content"] = arguments.pop("content_base64")
    if d.group in (Group.WRITE, Group.EXEC):
        arguments["idempotency_key"] = context.idempotency_key
    return arguments


async def _host_call(
    context: Any, d: Definition, params: Mapping[str, Any]
) -> dict[str, Any]:
    answer = await workspace_host(context).call(
        tool_name(d.op_id), _host_arguments(context, d, params)
    )
    return {"value": _checked(d.result, answer)}


async def _files(
    context: Any, d: Definition, params: Mapping[str, Any]
) -> dict[str, Any]:
    """A call with ``workspace_id`` goes to the host; one without runs the root variant."""
    if params.get("workspace_id") is None:
        return {"value": _checked(d.result, ROOT_VARIANTS[d.op_id](params))}
    return await _host_call(context, d, params)


VCS_ACTIONS: Mapping[str, str] = MappingProxyType(
    {
        "workspace.vcs.status": "status",
        "workspace.vcs.diff": "status",
        "workspace.vcs.stage": "stage_hunks",
        "workspace.vcs.unstage": "unstage_hunks",
        "workspace.vcs.commit": "commit",
        "workspace.vcs.branch": "branch",
        "workspace.vcs.switch": "switch",
        "workspace.vcs.push": "push",
    }
)


async def handle_vcs(
    context: Any, d: Definition, params: Mapping[str, Any]
) -> dict[str, Any]:
    """Fetch the checkout ref from the host, then call ``rm_workspace_vcs`` with it.

    The pair ``{checkout_id, fence_token}`` is kept for this call only. The fence token is
    never returned, logged or traced. A refused or malformed ref refuses the operation and
    no manager call is made.
    """
    host = workspace_host(context)
    ref = await host.call(
        "workspace_checkout_ref", {"workspace_id": params["workspace_id"]}
    )
    checkout, fence = ref.get("checkout_id"), ref.get("fence_token")
    if not (
        isinstance(checkout, str) and checkout and isinstance(fence, str) and fence
    ):
        raise OperationRefused("RECORD_INVALID")
    arguments = {
        **{k: v for k, v in params.items() if v is not None},
        "action": VCS_ACTIONS[d.op_id],
        "checkout_id": checkout,
        "fence_token": fence,
    }
    answer = await host.call_manager("rm_workspace_vcs", arguments)
    return {"value": _checked(m.OpenRecord, answer)}


# ---- engine changesets (contracts/engine-changesets.md) ----------------------------------

ENGINE_METHODS: Mapping[str, str] = MappingProxyType(
    {
        "workspace.changeset.list": "ListDrafts",
        "workspace.changeset.propose": "SubmitDraft",
        "workspace.changeset.get": "GetDraft",
        "workspace.changeset.discard": "DiscardDraft",
        "workspace.changeset.accept_hunks": "AcceptHunks",
        "workspace.changeset.impact": "PreviewImpact",
    }
)


def _engine_payload(
    d: Definition, params: Mapping[str, Any], key: str | None
) -> dict[str, Any]:
    body = {k: v for k, v in params.items() if v is not None and v != ()}
    if d.op_id == "workspace.changeset.list":
        body["states"] = ["Open", "Stale"]
    if d.op_id == "workspace.changeset.impact" and ("draft_id" in body) == (
        "paths" in body
    ):
        raise OperationRefused("INVALID_ARGUMENT", {"field": "draft_id"})
    if d.op_id == "workspace.changeset.accept_hunks":
        body["idempotency_key"] = key
    return body


async def handle_changeset(
    context: Any, d: Definition, params: Mapping[str, Any]
) -> dict[str, Any]:
    """The engine owns changesets. A pinned engine without the method refuses
    ``CAPABILITY_ABSENT`` and nothing is sent."""
    from medulla.generated import METHOD_IDS

    from arbora.api.ops.engine_calls import engine_send

    method = ENGINE_METHODS[d.op_id]
    if method not in METHOD_IDS:
        raise OperationRefused("CAPABILITY_ABSENT", {"method": method})
    payload = _engine_payload(d, params, context.idempotency_key)
    answer = await engine_send(
        context, method, payload, idempotent=d.group is not Group.READ
    )
    value = answer if isinstance(answer, Mapping) else {}
    return {"value": _checked(d.result, {"schema_version": 1, **value})}


# ---- channel admission (ARBORA-OPS-R946.2) ----------------------------------------------


def channel_relay(context: Any) -> ChannelRelay:
    """The bound relay, or the SDK relay over the bound channel transport."""
    bound = context.services.get("workspace_channel_relay")
    if bound is not None:
        return bound
    transport = context.services.get("workspace_channel_transport")
    if transport is None:
        raise OperationRefused("WORKSPACE_LOCATION_UNREACHABLE")
    return SdkChannelRelay(transport)


async def handle_channel_open(
    context: Any, params: Mapping[str, Any]
) -> dict[str, Any]:
    kind = params["kind"]
    scope = KIND_SCOPES.get(kind)
    if scope is None:
        raise OperationRefused("CHANNEL_KIND_UNKNOWN")
    if scope not in context.caller.effective_scopes:
        raise OperationRefused("SCOPE_REQUIRED", {"missing_scopes": [scope]})
    workspace_id = params["workspace_id"]
    if kind in EXEC_KINDS:
        await require_exec_rights(context, workspace_id)
    session, last = params.get("session_id"), params.get("last_seq")
    if (session is None) != (last is None):
        raise OperationRefused("INVALID_ARGUMENT", {"field": "session_id"})
    broker: ChannelBroker = (
        context.services.get("workspace_channels") or default_broker()
    )
    principal, tenant = context.caller.principal, context.caller.tenant
    await broker.sweep()
    await broker.reserve(principal)
    opened = None
    try:
        opened = await channel_relay(context).open(
            kind=kind,
            principal=principal,
            tenant=tenant,
            params={"workspace_id": workspace_id, **params.get("open_params", {})},
            resume=None if session is None else (session, last),
        )
        if opened.required_scope != scope:
            raise OperationRefused("HOST_CONTRACT_UNSUPPORTED")
        ticket = await broker.issue(
            principal=principal,
            tenant=tenant,
            workspace_id=workspace_id,
            kind=kind,
            opened=opened,
            on_close=_receipts_on_close(context, workspace_id)
            if kind == "terminal"
            else None,
        )
    except BaseException:
        if opened is not None:
            await opened.channel.close()
        await broker.release(principal)
        raise
    record = m.ChannelOpen(
        schema_version=1,
        channel_id=ticket.channel_id,
        session_id=ticket.session_id,
        kind=kind,
        resume_window_ms=opened.resume_window_ms,
        max_message_bytes=opened.max_message_bytes,
        replay_bytes=opened.replay_bytes,
        last_seq=opened.channel.last_received,
    )
    return {"value": record.model_dump(mode="json")}


def _receipts_on_close(context: Any, workspace_id: str) -> Any:
    async def write() -> None:
        await write_terminal_receipts(context, workspace_id)

    return write


# ---- the one handler ---------------------------------------------------------------------


async def handle_workspace_op(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    d = BY_ID[op.id]
    workspace_id = params.get("workspace_id")
    await resolve_workspace(context, workspace_id, op)
    if d.op_id == CHANNEL_OP:
        return await handle_channel_open(context, params)
    if d.group is Group.EXEC:
        await require_exec_rights(context, workspace_id)
    if d.op_id.startswith("workspace.files."):
        return await _files(context, d, params)
    if d.op_id in VCS_ACTIONS:
        return await handle_vcs(context, d, params)
    if d.op_id in ENGINE_METHODS:
        return await handle_changeset(context, d, params)
    value = await _host_call(context, d, params)
    if (
        d.op_id == "workspace.capabilities.get"
        and value["value"]["workspace_id"] != workspace_id
    ):
        raise OperationRefused("RECORD_INVALID")
    return value
