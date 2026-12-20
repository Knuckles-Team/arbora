"""The door lists and serves every admitted connector's prompts, skills and resources.

ARBORA-FLEET-R102. The MCP door's ``prompts/list``, ``resources/list`` and
``resources/templates/list`` hold, besides arbora's own items, the prompts,
skills and ontology resources of every admitted connector under their fleet
names (``<server>/<prompt>`` for a prompt; a resource keeps its URI and carries
its server in its name and metadata). A connector's own agent prompts are
therefore arbora prompts. ``prompts/get`` and ``resources/read`` of such an item
answer through the fleet relay operations, so admission, scope and
``NOT_FOUND`` are the relay's own.

Nothing is fetched from a connector to build a list: the lists read the
admitted catalog snapshot (``MultiplexerOps.relay_list``), which already filters
each item by what the caller may see. The server pages the lists it returns.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from typing import Any, Literal

from fastmcp.exceptions import NotFoundError
from fastmcp.prompts import Message, Prompt, PromptArgument, PromptResult
from fastmcp.resources import Resource, ResourceContent, ResourceResult
from fastmcp.resources.template import ResourceTemplate
from fastmcp.server.middleware import Middleware
from pydantic import AnyUrl

from arbora.api.invoke.steps import surface_caller_admitted
from arbora.fleet.multiplexer_ops import resource_uri, template_matches
from arbora.fleet.session_notifications import (
    DOOR,
    ChangeSurface,
    ListChangeLedger,
    publish,
)

__all__ = [
    "FLEET_NAME_SEPARATOR",
    "ConnectorContentDoor",
    "fleet_prompt_name",
    "split_fleet_prompt_name",
]

logger = logging.getLogger(__name__)

FLEET_NAME_SEPARATOR = "/"
#: One catalog page; the snapshot is in memory, so a page costs no round trip.
_PAGE = 100
#: The most items one list carries, so a list never grows with the fleet.
MAX_LISTED = 1000
_RESOURCE_KINDS = frozenset({"resource", "skill"})


def fleet_prompt_name(server: str, name: str) -> str:
    """The door name of one connector prompt."""
    return f"{server}{FLEET_NAME_SEPARATOR}{name}"


def split_fleet_prompt_name(door_name: str) -> tuple[str, str] | None:
    """The ``(server, prompt)`` a door name stands for, or ``None``."""
    server, sep, name = door_name.partition(FLEET_NAME_SEPARATOR)
    return (server, name) if sep and server and name else None


def _meta(row: Mapping[str, Any]) -> dict[str, Any]:
    meta = dict(row.get("_meta") or {}) if isinstance(row.get("_meta"), Mapping) else {}
    meta["team.knuckles/fleet"] = {"server": row.get("server"), "kind": row.get("kind")}
    return meta


def _arguments(row: Mapping[str, Any]) -> list[dict[str, Any]]:
    declared = row.get("arguments")
    if not isinstance(declared, Sequence) or isinstance(declared, str):
        return []
    return [dict(a) for a in declared if isinstance(a, Mapping) and a.get("name")]


def _prompt(row: Mapping[str, Any]) -> Prompt:
    return Prompt(
        name=fleet_prompt_name(str(row["server"]), str(row["name"])),
        title=row.get("title") or None,
        description=str(row.get("description") or "") or None,
        arguments=[PromptArgument(**a) for a in _arguments(row)] or None,
        meta=_meta(row),
    )


def _mime(row: Mapping[str, Any]) -> str | None:
    value = row.get("mimeType") or row.get("mime_type")
    return str(value) if value else None


def _resource(row: Mapping[str, Any]) -> Resource:
    return Resource(
        uri=AnyUrl(resource_uri(str(row["kind"]), str(row["name"]))),
        name=fleet_prompt_name(str(row["server"]), str(row["name"])),
        description=str(row.get("description") or "") or None,
        mime_type=_mime(row) or "text/plain",
        meta=_meta(row),
    )


def _template(row: Mapping[str, Any]) -> ResourceTemplate:
    return ResourceTemplate(
        uri_template=str(row["name"]),
        name=fleet_prompt_name(str(row["server"]), str(row["name"])),
        description=str(row.get("description") or "") or None,
        mime_type=_mime(row) or "text/plain",
        parameters={},
        meta=_meta(row),
    )


def _message(raw: Mapping[str, Any]) -> Message:
    from mcp import types as mcp_types
    from pydantic import TypeAdapter, ValidationError

    role: Literal["user", "assistant"] = (
        "assistant" if str(raw.get("role")) == "assistant" else "user"
    )
    content = raw.get("content")
    try:
        block = TypeAdapter(mcp_types.ContentBlock).validate_python(content)
    except ValidationError:
        block = mcp_types.TextContent(type="text", text=str(raw.get("text") or ""))
    return Message(block, role=role)


def _rendered(value: Mapping[str, Any]) -> PromptResult:
    messages = [
        _message(m) for m in value.get("messages") or () if isinstance(m, Mapping)
    ]
    meta = value.get("_meta")
    return PromptResult(
        messages,
        description=str(value.get("description") or "") or None,
        meta=dict(meta) if isinstance(meta, Mapping) else None,
    )


def _relay_value(payload: Mapping[str, Any]) -> Mapping[str, Any]:
    """The relay's answer value, or the typed refusal as an MCP error."""
    if payload.get("ok"):
        result = payload.get("result")
        value = result.get("value") if isinstance(result, Mapping) else None
        if isinstance(value, Mapping):
            return value
        raise NotFoundError("fleet item is unavailable")
    error = payload.get("error")
    code = error.get("code") if isinstance(error, Mapping) else None
    if code == "NOT_FOUND":
        raise NotFoundError("fleet item is unavailable")
    raise ValueError(f"the connector refused the read ({code or 'UNKNOWN'})")


class ConnectorContentDoor(Middleware):
    """Compose the admitted catalog's prompts and resources into the door lists."""

    def __init__(self, binding: Any) -> None:
        self._binding = binding
        self._signature: tuple[Any, ...] | None = None
        #: Who is owed a prompts or resources notice (ARBORA-FLEET-R102.1).
        self.ledger = ListChangeLedger()

    def _caller(self) -> Any | None:
        caller = self._binding.projection.caller_for_request()
        return caller if surface_caller_admitted(caller) else None

    async def _rows(self, family: str) -> list[Mapping[str, Any]]:
        """The caller's catalog rows of one family, from the snapshot, capped."""
        caller = self._caller()
        if caller is None:
            return []
        rows: list[Mapping[str, Any]] = []
        cursor: str | None = None
        while len(rows) < MAX_LISTED:
            params: dict[str, Any] = {"limit": _PAGE}
            if cursor:
                params["cursor"] = cursor
            page = await self._binding.ops.relay_list(caller, family, **params)
            rows.extend(r for r in page.get("items", ()) if r.get("server"))
            cursor = page.get("next_cursor")
            if not cursor:
                break
        return rows[:MAX_LISTED]

    async def on_list_prompts(self, context: Any, call_next: Any) -> Any:
        own = list(await call_next(context))
        try:
            return [*own, *(_prompt(r) for r in await self._rows("prompts"))]
        except PermissionError:
            return own

    async def on_list_resources(self, context: Any, call_next: Any) -> Any:
        own = list(await call_next(context))
        try:
            rows = await self._rows("resources")
        except PermissionError:
            return own
        return [*own, *(_resource(r) for r in rows if r["kind"] in _RESOURCE_KINDS)]

    async def on_list_resource_templates(self, context: Any, call_next: Any) -> Any:
        own = list(await call_next(context))
        try:
            rows = await self._rows("resources")
        except PermissionError:
            return own
        return [*own, *(_template(r) for r in rows if r["kind"] == "resource_template")]

    async def on_get_prompt(self, context: Any, call_next: Any) -> Any:
        try:
            return await call_next(context)
        except NotFoundError:
            target = split_fleet_prompt_name(str(context.message.name))
            caller = self._caller()
            if target is None or caller is None:
                raise
        payload = await self._relay(
            caller,
            "fleet.prompts.get",
            {
                "server": target[0],
                "name": target[1],
                "arguments": dict(context.message.arguments or {}),
            },
        )
        return _rendered(_relay_value(payload))

    async def on_read_resource(self, context: Any, call_next: Any) -> Any:
        try:
            return await call_next(context)
        except NotFoundError:
            caller = self._caller()
            uri = str(context.message.uri)
            server = await self._server_of(uri) if caller is not None else None
            if server is None:
                raise
        payload = await self._relay(
            caller, "fleet.resources.read", {"server": server, "uri": uri}
        )
        value = _relay_value(payload)
        return ResourceResult(
            [
                ResourceContent(
                    str(value.get("text") or ""),
                    mime_type=str(value.get("mimeType") or "text/plain"),
                )
            ]
        )

    async def _relay(self, caller: Any, op: str, params: Mapping[str, Any]) -> Any:
        from arbora.api.mcp.verbs import invoke_and_render

        return await invoke_and_render(
            self._binding.projection,
            caller,
            op,
            params,
            plan_ref=None,
            idempotency_key=None,
            resolution=None,
        )

    async def _server_of(self, uri: str) -> str | None:
        """The connector whose item ``uri`` names: a resource, skill or template."""
        for row in await self._rows("resources"):
            kind, name = str(row["kind"]), str(row["name"])
            if kind in _RESOURCE_KINDS and resource_uri(kind, name) == uri:
                return str(row["server"])
            if kind == "resource_template" and template_matches(name, uri):
                return str(row["server"])
        return None

    async def admitted_signature(self) -> tuple[Any, ...]:
        """What the admitted catalog holds, so a change can be announced."""
        return await self._binding.ops.admitted_signature()

    async def refresh_and_notify(self, mcp: Any) -> bool:
        """Owe the lists a notice when admission changed, and send what is owed.

        The prompts and resources notices of this door and of the use-case
        controller share one ledger; a notice that failed to send is sent again
        by the next pass.
        """
        signature = await self.admitted_signature()
        previous, self._signature = self._signature, signature
        changed = previous != signature
        if changed:
            self.ledger.changed([DOOR], ChangeSurface.PROMPTS)
            self.ledger.changed([DOOR], ChangeSurface.RESOURCES)
        await publish(self.ledger, ChangeSurface.PROMPTS, mcp.notify_prompts_changed)
        await publish(
            self.ledger, ChangeSurface.RESOURCES, mcp.notify_resources_changed
        )
        return changed
