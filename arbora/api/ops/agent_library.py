"""Agent Library operations over the engine ``AgentLibrary`` method (ARBORA-OPS-R912).

The tenant Agent Library is the engine's own record: arbora forwards each call
as the verified caller and keeps no item. The engine library holds agents only,
so a ``kind`` of ``tool`` refuses ``UNAVAILABLE`` until the
engine serves a kind read. ``list`` and ``summary`` need the engine list op;
until the pinned client carries it they refuse ``UNAVAILABLE`` as well, and a
pinned release that serves it needs no arbora change.
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Any, Literal

from pydantic import Field, ValidationError

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops._common import Params, build_read_op, build_write_op
from arbora.api.ops.engine_calls import engine_send, unavailable
from arbora.api.registry import Effect, OpSpec

READ_SCOPE = "agent:library-read"
WRITE_SCOPE = "agent:library-write"
_PAGE = 200
_SUMMARY_PAGES = 50
_ID = Field(min_length=1, max_length=256)
Kind = Literal["agent", "tool"]
Lifecycle = Literal["published", "retired", "withdrawn"]


class LibraryResult(Params):
    value: dict[str, Any]


class ListParams(Params):
    kind: Kind = "agent"
    lifecycle: Lifecycle | None = None
    limit: int = Field(default=50, ge=1, le=_PAGE)
    cursor: str | None = Field(default=None, min_length=1, max_length=512)


class GetParams(Params):
    id: str = _ID
    kind: Kind = "agent"


class WriteParams(Params):
    item: dict[str, Any]
    kind: Kind = "agent"
    expected_revision: int | None = Field(default=None, ge=0)
    #: The connector pack the agent is bound to (ARBORA-OPS-R968); it must name a pack.
    pack_id: str | None = Field(default=None, min_length=1, max_length=256)


class DeleteParams(Params):
    id: str = _ID
    kind: Kind = "agent"
    expected_revision: int | None = Field(default=None, ge=0)


class SummaryParams(Params):
    kind: Kind = "agent"


class A2aParams(Params):
    id: str = _ID


def pack_of(entry: Mapping[str, Any]) -> str | None:
    """The connector pack an entry is bound to: its ``mcp_server`` dependency, else null."""
    for dependency in entry.get("tools") or ():
        if isinstance(dependency, Mapping) and dependency.get("kind") == "mcp_server":
            return str(dependency["component_id"])
    return None


def _with_pack(entry: Mapping[str, Any]) -> dict[str, Any]:
    return {**entry, "pack_id": pack_of(entry)}


async def _require_pack(context: Any, pack_id: str) -> None:
    """A ``pack_id`` that names no pack of ``ingest.packs.list`` is ``INVALID_ARGUMENT``."""
    runner = context.services.get("ingest_runner")
    if runner is None:
        raise unavailable("the connector packs are not composed")
    inventory = await runner.list_packs(tenant=_tenant(context), caller=context.caller)
    if pack_id not in {pack.pack_id for pack in inventory.packs}:
        raise OperationRefused("INVALID_ARGUMENT", {"field": "pack_id"})


def _bound_to(item: Mapping[str, Any], pack_id: str) -> dict[str, Any]:
    """The item with its one pack binding: an ``mcp_server`` dependency among the tools."""
    import hashlib

    others = [
        dependency
        for dependency in item.get("tools") or ()
        if not (
            isinstance(dependency, Mapping) and dependency.get("kind") == "mcp_server"
        )
    ]
    binding = {
        "component_id": pack_id,
        "definition_digest": "sha256:" + hashlib.sha256(pack_id.encode()).hexdigest(),
        "kind": "mcp_server",
    }
    return {**item, "tools": [*others, binding]}


async def _item_with_pack(context: Any, params: Mapping[str, Any]) -> dict[str, Any]:
    """The item to publish: bound to the named pack once that pack is known."""
    if params.get("pack_id") is None:
        return params["item"]
    await _require_pack(context, params["pack_id"])
    return _bound_to(params["item"], params["pack_id"])


def _only_agents(kind: str) -> None:
    if kind != "agent":
        raise unavailable("the engine library serves agents only; no kind read yet")


def _list_op_served() -> bool:
    """Whether the pinned engine client declares the library list op."""
    from medulla.generated import models

    return getattr(models, "AgentLibraryOpList", None) is not None


def _tenant(context: Any) -> str:
    return str(context.caller.tenant)


async def _ask_library(context: Any, op: dict[str, Any], *, write: bool = False) -> Any:
    return await engine_send(context, "AgentLibrary", {"op": op}, idempotent=write)


async def _library(
    context: Any, op: dict[str, Any], *, write: bool = False
) -> dict[str, Any]:
    answer = await _ask_library(context, op, write=write)
    if not isinstance(answer, Mapping):
        raise unavailable("the engine answered the library with an unknown shape")
    return dict(answer)


async def _page(context: Any, params: Mapping[str, Any]) -> dict[str, Any]:
    if not _list_op_served():
        raise unavailable("the pinned engine does not serve the library list op")
    op: dict[str, Any] = {
        "operation": "list",
        "tenant_id": _tenant(context),
        "limit": int(params.get("limit") or _PAGE),
    }
    for field in ("lifecycle", "cursor"):
        if params.get(field):
            op[field] = params[field]
    return await _library(context, op)


async def handle_agents_library_list(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    _only_agents(params.get("kind", "agent"))
    page = await _page(context, params)
    items = await _complete_all(context, page.get("entries", []))
    return {"value": {"items": items, "next_cursor": page.get("next_cursor")}}


async def _complete_all(context: Any, entries: Any) -> list[dict[str, Any]]:
    return [await _complete(context, entry) for entry in entries]


async def _complete(context: Any, entry: Mapping[str, Any]) -> dict[str, Any]:
    """The entry with its pack; a summary row without tools reads the head entry for it."""
    if "tools" not in entry and entry.get("agent_id"):
        head = await _current(context, entry["agent_id"])
        return {**entry, "pack_id": pack_of(head)}
    return _with_pack(entry)


async def handle_agents_library_get(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    _only_agents(params.get("kind", "agent"))
    entry = await _current(context, params["id"])
    return {
        "value": {"items": [_with_pack(entry)], "revision": entry.get("entry_revision")}
    }


async def _current(
    context: Any, agent_id: str, *, missing: str = "NOT_FOUND"
) -> dict[str, Any]:
    """One agent's head entry; an absent or foreign agent is one ``NOT_FOUND``.

    The engine answers ``current`` with the entry itself, or with null for an agent it
    does not hold. Only that null means absent: any other shape is ``UNAVAILABLE``, so an
    unreadable entry is never taken for a missing one.
    """
    answer = await _ask_library(
        context,
        {"operation": "current", "agent_id": agent_id, "tenant_id": _tenant(context)},
    )
    if answer is None:
        raise OperationRefused(missing)
    return _entry_of(answer, agent_id)


def _entry_of(answer: Any, agent_id: str) -> dict[str, Any]:
    if not isinstance(answer, Mapping) or answer.get("agent_id") != agent_id:
        raise unavailable("the engine answered the library with an unknown shape")
    return dict(answer)


async def current_entry(context: Any, agent_id: str) -> dict[str, Any]:
    """One agent's head library entry as the verified caller (a public read for gates)."""
    return await _current(context, agent_id)


def _draft(item: Mapping[str, Any], context: Any) -> dict[str, Any]:
    """The item as a validated engine draft in the caller's tenant."""
    from medulla.generated.decision import AgentLibraryEntryDraft

    try:
        draft = AgentLibraryEntryDraft.model_validate(
            {**item, "tenant_id": _tenant(context)}
        )
    except ValidationError as exc:
        raise OperationRefused(
            "INVALID_ARGUMENT", {"errors": exc.error_count()}
        ) from exc
    return draft.model_dump(mode="json")


def _mutation_context(
    context: Any, purpose: str, expected: int | None
) -> dict[str, Any]:
    from arbora.api.domain.mcp_server.mutation_context import mutation_context as build

    return {**build(context.caller.session, purpose), "expected_revision": expected}


async def _write(
    context: Any, params: Mapping[str, Any], *, expect_existing: bool
) -> dict[str, Any]:
    _only_agents(params.get("kind", "agent"))
    draft = _draft(await _item_with_pack(context, params), context)
    expected = params.get("expected_revision")
    if expect_existing and expected is None:
        raise OperationRefused("REVISION_CONFLICT")
    request = {
        "context": _mutation_context(context, "agent_library.publish", expected),
        "entry": draft,
    }
    answer = await _library(
        context, {"operation": "publish", "request": request}, write=True
    )
    entry = _with_pack(answer.get("entry", {}))
    return {"value": {"item": entry, "revision": entry.get("entry_revision")}}


async def publish_entry(
    context: Any, item: Mapping[str, Any], *, expected_revision: int | None = None
) -> dict[str, Any]:
    """Publish one agent entry as the verified caller (a public write for the host)."""
    answer = await _write(
        context,
        {"item": item, "expected_revision": expected_revision},
        expect_existing=expected_revision is not None,
    )
    return dict(answer["value"]["item"])


async def handle_agents_library_create(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    return await _write(context, params, expect_existing=False)


async def handle_agents_library_update(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    return await _write(context, params, expect_existing=True)


async def retire_entry(
    context: Any, agent_id: str, *, expected_revision: int | None = None
) -> None:
    """Retire one agent entry as the verified caller (a public write for the host)."""
    request = {
        "agent_id": agent_id,
        "context": _mutation_context(
            context, "agent_library.retire", expected_revision
        ),
    }
    await _library(context, {"operation": "retire", "request": request}, write=True)


async def handle_agents_library_delete(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    _only_agents(params.get("kind", "agent"))
    await retire_entry(
        context, params["id"], expected_revision=params.get("expected_revision")
    )
    return {"value": {"id": params["id"], "retired": True}}


async def handle_agents_library_summary(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Counts by lifecycle, paged through the engine list until it is exhausted."""
    _only_agents(params.get("kind", "agent"))
    counts: dict[str, int] = {}
    cursor: str | None = None
    for _ in range(_SUMMARY_PAGES):
        page = await _page(context, {"limit": _PAGE, "cursor": cursor})
        for entry in page.get("entries", []):
            lifecycle = str(entry.get("lifecycle", "unknown"))
            counts[lifecycle] = counts.get(lifecycle, 0) + 1
        cursor = page.get("next_cursor")
        if not cursor:
            return {"value": {"counts": counts, "total": sum(counts.values())}}
    raise unavailable("the library is larger than one summary can count")


async def handle_agents_library_a2a(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """The A2A card of one published agent, built from its library entry."""
    entry = await _current(context, params["id"])
    if entry.get("lifecycle") != "published":
        raise OperationRefused("NOT_FOUND")
    skills = [
        {"id": str(s["component_id"]), "name": str(s["component_id"])}
        for s in entry.get("skills", [])
        if isinstance(s, Mapping) and "component_id" in s
    ]
    card = {
        "name": entry["agent_id"],
        "description": entry.get("role", ""),
        "version": entry.get("version", ""),
        "skills": skills,
        "default_input_modes": ["text/plain"],
        "default_output_modes": ["text/plain"],
    }
    return {"value": {"agent_card": card}}


def _read(op_id: str, summary: str, example: str, params: type[Params]) -> OpSpec:
    return build_read_op(
        op_id=op_id,
        summary=summary,
        examples=(example,),
        params=params,
        result=LibraryResult,
        handler=f"{__name__}.handle_{op_id.replace('.', '_')}",
        scope=READ_SCOPE,
    )


def _mutate(
    op_id: str,
    summary: str,
    example: str,
    params: type[Params],
    effect: Effect = Effect.WRITE,
) -> OpSpec:
    return build_write_op(
        effect=effect,
        op_id=op_id,
        summary=summary,
        examples=(example,),
        params=params,
        result=LibraryResult,
        handler=f"{__name__}.handle_{op_id.replace('.', '_')}",
        scope=WRITE_SCOPE,
    )


#: Writes the engine replays by the idempotency key the pipeline forwards.
NATIVE_IDEMPOTENCY: Mapping[str, str] = MappingProxyType(
    {
        "agents.library.create": "medulla:AgentLibrary",
        "agents.library.update": "medulla:AgentLibrary",
        "agents.library.delete": "medulla:AgentLibrary",
    }
)


def operations() -> tuple[OpSpec, ...]:
    return (
        _read(
            "agents.library.list",
            "List the tenant Agent Library",
            "list the agent library",
            ListParams,
        ),
        _read(
            "agents.library.get",
            "Read one library agent",
            "show this library agent",
            GetParams,
        ),
        _read(
            "agents.library.summary",
            "Count the library by lifecycle",
            "how many agents are in the library",
            SummaryParams,
        ),
        _read(
            "agents.library.a2a",
            "Read the A2A card of one library agent",
            "agent card for this library agent",
            A2aParams,
        ),
        _mutate(
            "agents.library.create",
            "Publish a new library agent",
            "add an agent to the library",
            WriteParams,
        ),
        _mutate(
            "agents.library.update",
            "Publish a new revision of a library agent",
            "update this library agent",
            WriteParams,
        ),
        _mutate(
            "agents.library.delete",
            "Retire a library agent",
            "retire this library agent",
            DeleteParams,
            Effect.DESTRUCTIVE,
        ),
    )


specs = operations
