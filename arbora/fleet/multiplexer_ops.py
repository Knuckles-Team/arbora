"""Registry-facing dynamic fleet operations; MCP wiring is a separate cutover."""

from __future__ import annotations

import builtins
import hashlib
import json
import logging
import re
import time
from collections.abc import Awaitable, Callable, Container, Iterable, Mapping, Sequence
from functools import partial
from types import MappingProxyType
from typing import Any, cast

from arbora.api.domain.fleet.job_loads import JobLoadResult
from arbora.core.action_names import is_destructive_action, is_read_name
from arbora.core.answer_json import answer_default
from arbora.core.call_facts import asked_once, shared_fact
from arbora.core.fleet_errors import FleetServerNotFound, ToolNotCallable
from arbora.fleet.catalog_items import CatalogItem, FleetCatalog, ItemKind
from arbora.fleet.engine_standing import EngineStanding, Part, or_unasked
from arbora.fleet.multiplexer_guards import (
    item_binding,
    load_cap_refusal,
    require_delegate_scope,
)
from arbora.fleet.multiplexer_pins import PinOperations
from arbora.fleet.person_questions import refuse_unanswered
from arbora.fleet.pin_store import PinStore
from arbora.fleet.release_proof import (
    as_declared_to,
    asked_scopes,
    is_unread,
    known_facts,
    release_fields,
)
from arbora.fleet.server_registry import record_refusal
from arbora.fleet.server_report import class_row, no_probe, registered_names
from arbora.fleet.session_loads import LoadCapExceeded, SessionLoads

logger = logging.getLogger(__name__)

Loadable = Callable[[CatalogItem, Any], Awaitable[bool]]
Mount = Callable[[CatalogItem, Callable[..., Awaitable[Any]] | None], Awaitable[None]]
Notify = Callable[[str], Awaitable[bool]]
Invoke = Callable[[str, Mapping[str, Any], Any, str], Awaitable[Any]]
Health = Callable[[], Mapping[str, Any]]
SessionKeyFor = Callable[[Any], str | None]
NativeName = Callable[[CatalogItem], str]
ReadItem = Callable[[CatalogItem, Mapping[str, Any], Any], Awaitable[Any]]
#: Fill the live protocol rows (input schema, annotations) of named servers.
Prime = Callable[[Iterable[str]], Awaitable[None]]
#: Re-probe named servers now; answers each server's tool count and error.
Refresh = Callable[[Iterable[str]], Awaitable[Mapping[str, Any]]]
#: The most servers one explicit catalog refresh names.
MAX_REFRESH_SERVERS = 32
#: The coverage registry reader and endpoint lister for ``status``.
CoverageRegistry = Callable[[], tuple[Any, ...]]
CoverageEndpoints = Callable[[], tuple[Any, ...]]
UnadmittedServers = Callable[[], list[str]]

#: A server-filtered search primes at most this many servers.
_MAX_PRIMED_SERVERS = 8
#: A connector group: a lowercase word of 2 to 24 letters and digits
#: (ARBORA-FLEET-R061).
_GROUP = re.compile(r"[a-z0-9]{2,24}")


def _require_valid_groups(groups: Iterable[str]) -> None:
    """Refuse a group name the caller could not have loaded by."""
    from arbora.api.invoke.pipeline import OperationRefused

    for group in groups:
        if not isinstance(group, str) or _GROUP.fullmatch(group) is None:
            raise OperationRefused(
                "FLEET_GROUP_INVALID",
                {
                    "group": str(group),
                    "reason": "groups are 2..24 lowercase letters and digits",
                },
            )


def _default_coverage_registry() -> tuple[Any, ...]:
    """The org registry: the ``connectors`` group of ``workspace.yml``."""
    from arbora.fleet.coverage import registered_connectors
    from arbora.fleet.onboarding_capture import self_served_connectors

    return registered_connectors(exclude=self_served_connectors())


def _default_coverage_endpoints() -> tuple[Any, ...]:
    """The deployed MCP config's enabled endpoints, self-served excluded."""
    from arbora.fleet.onboarding_capture import (
        configured_fleet_endpoints,
        self_served_connectors,
    )

    return configured_fleet_endpoints(exclude=self_served_connectors())


async def _no_prime(_servers: Iterable[str]) -> None:
    return None


#: What a server declares to the person who asks now; ``None`` when to all the same.
OwnEffects = Callable[[str], Awaitable[Mapping[str, str] | None]]


async def _same_for_everybody(_server: str) -> None:
    return None


#: What a server without a pack tells the person who asks now, by the id of the item.
#: ``None`` when it tells everybody the same.
OwnTools = Mapping[str, CatalogItem] | None
OwnItems = Callable[[str], Awaitable[OwnTools]]

ToolRecorder = Callable[[Any, list[dict[str, str]]], Awaitable[None]]


def _schema_digest(item: CatalogItem) -> str:
    """The hex digest of one tool's schema: its fingerprint, else a hash of the schema."""
    fingerprint = (item.schema_fingerprint or "").removeprefix("sha256:")
    if len(fingerprint) == 64:
        return fingerprint
    canonical = json.dumps(dict(item.schema), sort_keys=True, default=answer_default)
    return hashlib.sha256(canonical.encode()).hexdigest()


#: The pack status vocabulary of the fleet census (ARBORA-FLEET-R040.3).
PACK_SERVED = "served"
PACK_REGISTERED_UNPUBLISHED = "registered_unpublished"
PACK_NOT_IN_FLEET = "not_in_fleet"
#: Arbora has not read the engine's catalog or the connector's own list yet, so it does
#: not know the status.
PACK_NOT_READ = "not_read"
#: The engine holds a pack of the last start; this start has not compared it yet. Its
#: tools can be called, since each call asks the engine for them (ARBORA-FLEET-R041.28).
PACK_NOT_CONFIRMED = "not_confirmed"


def _served_when_read(server: str) -> str:
    """``served`` once arbora knows what the connector declares since the start."""
    return {True: PACK_NOT_READ, False: PACK_SERVED}[is_unread(server)]


def _one_line(text: str) -> str:
    line = text.strip().splitlines()[0] if text.strip() else ""
    return line[:160]


def _tool_verb(item: CatalogItem | None) -> str:
    """``ask`` for a tool that reads, ``act`` for any other."""
    if item is None:
        return "act"
    hint = getattr(item.annotations, "get", lambda _k, _d=None: None)("readOnlyHint")
    if hint is not None:
        return "ask" if hint else "act"
    if is_destructive_action(item.name):
        return "act"
    tokens = item.name.casefold().split("_")
    return "ask" if any(is_read_name(t) for t in tokens[:2]) else "act"


def _may_know(caller: Any, server: str) -> bool:
    """Whether the caller could use a connector whose tools nobody lists now."""
    scopes, asked = caller.effective_scopes, asked_scopes(server)
    return "fleet:control" in scopes or (asked is not None and asked <= scopes)


def _require_discover_scope(caller: Any) -> None:
    if "mcp:discover" not in caller.effective_scopes:
        raise PermissionError("mcp:discover is required")


#: Catalog kinds that each relayed MCP list family covers.
RELAY_KINDS: Mapping[str, tuple[ItemKind, ...]] = MappingProxyType(
    {
        "prompts": ("prompt",),
        "resources": ("resource", "resource_template", "skill"),
    }
)
_SKILL_SCHEME = "skill://"
_SKILL_MAIN = "/SKILL.md"


def resource_uri(kind: str, name: str) -> str:
    """The MCP resource URI a catalog resource or skill item is read by."""
    if kind == "skill":
        return f"{_SKILL_SCHEME}{name}{_SKILL_MAIN}"
    return name


_TEMPLATE_VARIABLE = re.compile(r"\{([A-Za-z0-9_]+)(\*?)\}")


def template_matches(template: str, uri: str) -> bool:
    """Whether ``uri`` is one expansion of an RFC 6570 level-1 template.

    ``{name}`` matches one path segment; ``{name*}`` matches the rest of the
    path. A template without variables matches nothing (it is a resource).
    """
    parts: list[str] = []
    position = 0
    for match in _TEMPLATE_VARIABLE.finditer(template):
        parts.append(re.escape(template[position : match.start()]))
        parts.append(".+" if match.group(2) else "[^/]+")
        position = match.end()
    if not parts:
        return False
    parts.append(re.escape(template[position:]))
    return re.fullmatch("".join(parts), uri) is not None


def _surface_item_id(family: str, server: str, ident: str) -> str:
    if family == "prompts":
        return f"fleet:prompt:{server}/{ident}"
    if ident.startswith(_SKILL_SCHEME) and ident.endswith(_SKILL_MAIN):
        name = ident[len(_SKILL_SCHEME) : -len(_SKILL_MAIN)]
        return f"fleet:skill:{server}/{name}"
    return f"fleet:resource:{server}/{ident}"


def _stored_part(item: CatalogItem) -> Part:
    return item.part or (item.kind, item.name)


def _part_of(family: str, ident: str, item: CatalogItem | None) -> Part:
    """What of the pack is read: a file of a skill belongs to the skill.

    Without an item the connector may be out; its record still says why.
    """
    if ident.startswith(_SKILL_SCHEME):
        return "skill", ident[len(_SKILL_SCHEME) :].partition("/")[0]
    return _stored_part(item) if item else (RELAY_KINDS[family][0], ident)


async def _nothing_of_its_own(_server: str) -> None:
    """The server tells everybody the same, so the shared catalog has it all."""


class MultiplexerOps(PinOperations):
    """Discover, mount and track items under injected caller authority.

    The native tool body is only an ``invoke('fleet.call')`` wrapper. The final
    MCP cutover owns registration and session-visibility middleware; it must
    use :meth:`dispatchable` for both tools/list and tools/call.
    """

    def __init__(
        self,
        *,
        catalog: FleetCatalog,
        sessions: SessionLoads,
        loadable: Loadable,
        mount: Mount,
        notify: Notify,
        invoke: Invoke,
        health: Health,
        session_key_for: SessionKeyFor | None = None,
        callable_item: Loadable | None = None,
        native_name: NativeName | None = None,
        read_item: ReadItem | None = None,
        prime: Prime | None = None,
        refresh: Refresh | None = None,
        pin_store: PinStore | None = None,
        coverage_registry: CoverageRegistry | None = None,
        coverage_endpoints: CoverageEndpoints | None = None,
        unadmitted_servers: UnadmittedServers | None = None,
        pack_rejections: Callable[[], Mapping[str, str]] | None = None,
        served_unadmitted: Callable[[], Iterable[str]] | None = None,
        catalog_read: Callable[[], bool] = lambda: True,
        unconfirmed: Callable[[], Container[str]] = frozenset,
        probe_for: Callable[[str], Mapping[str, Any] | None] = no_probe,
        tool_ranker: Callable[..., Awaitable[Sequence[str]]] | None = None,
        tool_recorder: ToolRecorder | None = None,
        standing: EngineStanding | None = None,
        own_effects: OwnEffects = _same_for_everybody,
        own_items: OwnItems = _nothing_of_its_own,
    ) -> None:
        self.catalog = catalog
        self._own_items = own_items
        self._own_effects = own_effects
        self._standing = or_unasked(standing, known_facts)
        #: Called with the caller and the tools one load made visible, so the
        #: attached workstream keeps them (ARBORA-HARNESS-PLUGINS-R017.1).
        self._tool_recorder = tool_recorder
        self.tool_ranker = tool_ranker
        self._prime = prime or _no_prime
        self._refresh = refresh
        self.sessions = sessions
        self._loadable = loadable
        self._mount = mount
        self._notify = notify
        self._invoke = invoke
        self._health = health
        self._session_key_for = session_key_for or (lambda _caller: None)
        self._callable_item = callable_item

        self._native_name = native_name or (lambda item: item.id)
        self._native_ids: dict[str, str] = {}
        self._read_item = read_item
        #: The durable per-principal pin store; without one, pin operations
        #: refuse ``UNAVAILABLE`` (ARBORA-FLEET-R059).
        self._pin_store = pin_store
        self._coverage_registry = coverage_registry or _default_coverage_registry
        self._coverage_endpoints = coverage_endpoints or _default_coverage_endpoints
        self._unadmitted_servers = unadmitted_servers or (lambda: [])
        #: Server name -> the engine's rejection code for its last pack import
        #: (ARBORA-FLEET-R095); empty when nothing was rejected.
        self._pack_rejections = pack_rejections or (lambda: {})
        #: Servers served from a live probe without an admitted pack (R096).
        self._served_unadmitted = served_unadmitted or (lambda: ())
        #: Whether the engine's catalog was read at least once since the start.
        self._catalog_read = catalog_read
        #: The connectors that this start has not compared with the engine yet.
        self._unconfirmed = unconfirmed
        self._probe_for = probe_for
        #: The last registry failure logged, so a repeated status call does not
        #: repeat the warning (ARBORA-FLEET-R060.6).
        self._registry_warned: str | None = None

    async def admitted_tool(self, caller: Any, server: str, tool: str) -> CatalogItem:
        """Return one call-authorized descriptor without requiring discovery scope."""
        require_delegate_scope(caller)
        # The verified EG record carries no schema or annotations; the
        # target's live probe does. Without it a read-only tool resolves as
        # a write, and the caller never learns the tool's parameters.
        await self._prime((server,))
        admit = partial(self._require_known, caller, server)
        item = await self.held_tool(server, tool, admit=admit)
        if item is None:
            item = await self._read_again(caller, server, tool, admit=admit)
        if item is None:
            raise ToolNotCallable("fleet tool is unavailable")
        await self._require_callable(item, caller)
        item = await self._as_declared(item)
        # A call is a use of the tool: the attached workstream keeps it (R017.1).
        await self._record_loaded_tools(caller, [item])
        return item

    async def _require_callable(self, item: CatalogItem, caller: Any) -> None:
        if not item.required_scopes.issubset(caller.effective_scopes):
            raise ToolNotCallable("child scopes are required")
        if (
            self._callable_item is None
            or await self._callable_item(item, caller) is not True
        ):
            raise ToolNotCallable("fleet call denied by policy")

    async def _require_known(
        self, caller: Any, server: str, item: CatalogItem | None
    ) -> None:
        """Only who could call the tool learns why nobody can now (R101.43)."""
        if item is not None:
            await self._require_callable(item, caller)
        elif not _may_know(caller, server):
            raise ToolNotCallable("fleet tool is unavailable")

    async def current_tool(self, server: str, tool: str) -> CatalogItem | None:
        """The tool as the engine holds it now; its server is not asked again."""
        item = await self.held_tool(server, tool, shared=False)
        return await self._if_held(item)

    async def _if_held(self, item: CatalogItem | None) -> CatalogItem | None:
        return None if item is None else await self._as_declared(item)

    async def _as_declared(self, item: CatalogItem) -> CatalogItem:
        """The tool as its connector declares it to the person who calls it now.

        The catalog that everybody reads holds no word of one person, so there an
        unproven tool of such a connector counts as destructive (R101.27).
        """
        if item.unproven_floor is None:
            return item
        effects = await self._own_effects(item.server or "")
        return item if effects is None else as_declared_to(item, effects)

    async def _read_again(
        self, caller: Any, server: str, tool: str, **options: Any
    ) -> CatalogItem | None:
        """The tool after its server was asked once more (ARBORA-FLEET-R071).

        Authority is the current catalog. A tool that the cached one does not hold is read
        from its server once (throttled per server) before the call is refused.
        """
        if self._refresh is None:
            return None
        told = await self._refresh((server,))
        item = await self.held_tool(server, tool, **options)
        if item is None and _may_know(caller, server):
            listed = await self._tool_item(server, tool)
            refuse_unanswered(server, tool, told, listed=listed is not None)
        return item

    async def held_tool(
        self, server: str, tool: str, *, shared: bool = True, **options: Any
    ) -> CatalogItem | None:
        """The tool of the catalog, once the engine says that it holds it (R101.41)."""
        alone = asked_once(partial(self._own_items, server))
        together = partial(shared_fact, ("own tools", server), alone)
        ways: dict[bool, Callable[[], Awaitable[OwnTools]]]
        ways = {True: together, False: alone}
        find = partial(self._tool_or_own, server, tool, ways[shared])
        part = ("tool", tool)
        return await self._standing.current(
            server, part, find, shared=shared, **options
        )

    async def _tool_or_own(
        self, server: str, tool: str, own: Callable[[], Awaitable[OwnTools]]
    ) -> CatalogItem | None:
        """The tool as the server tells it the caller alone, else as the catalog has it.

        The catalog can show such a tool because an administrator confirmed it. A call
        goes by what the server tells the caller now, compared with that.
        """
        told = await own()
        if told is None:
            return await self._tool_item(server, tool)
        return told.get(f"fleet:tool:{server}/{tool}")

    async def tool_status(self, caller: Any, server: str, tool: str) -> dict[str, str]:
        """One tool as the caller may load it now: ``ok`` with its digest, ``gone`` or ``denied``."""
        await self._prime((server,))
        item = await self._tool_item(server, tool)
        if item is None and self._refresh is not None:
            await self._refresh((server,))
            item = await self._tool_item(server, tool)
        if item is None:
            return {"status": "gone"}
        scopes: frozenset[str] = getattr(caller, "effective_scopes", frozenset())
        if not item.required_scopes <= scopes or not await self._loadable(item, caller):
            return {"status": "denied"}
        return {
            "status": "ok",
            "item": item.id,
            "schema_digest": "sha256:" + _schema_digest(item),
        }

    async def _tool_item(self, server: str, tool: str) -> CatalogItem | None:
        item = await self.catalog._raw_get(f"fleet:tool:{server}/{tool}")
        if (
            item is None
            or item.kind != "tool"
            or item.server != server
            or item.name != tool
        ):
            return None
        return item

    async def refresh_catalog(
        self, caller: Any, *, servers: Iterable[str] = ()
    ) -> dict[str, Any]:
        """Re-read the named servers' catalogs now, without a restart.

        ARBORA-FLEET-R070: the explicit refresh. Each server answers its tool
        count and probe error; a changed catalog is re-onboarded into the
        engine through the handshake. The op's own scopes gate the caller.
        """
        from arbora.api.invoke.pipeline import OperationRefused

        named = tuple(dict.fromkeys(servers))
        if not 1 <= len(named) <= MAX_REFRESH_SERVERS:
            raise OperationRefused(
                "INVALID_ARGUMENT",
                {"reason": f"name 1..{MAX_REFRESH_SERVERS} servers"},
            )
        if self._refresh is None:
            raise OperationRefused(
                "UNAVAILABLE", {"reason": "the catalog refresh is unavailable"}
            )
        return {"servers": dict(await self._refresh(named))}

    async def admitted_surface_item(
        self, caller: Any, family: str, server: str, ident: str
    ) -> CatalogItem:
        """Return one prompt, resource or skill the caller may read.

        ``ident`` is a prompt name or a resource URI. The item must be in the
        admitted catalog, visible to the caller and loadable under current
        policy; anything else is the same ``NOT_FOUND`` refusal, so a missing item and a
        hidden one cannot be told apart (ARBORA-FLEET-R040).
        """
        require_delegate_scope(caller)
        await self._prime((server,))
        item = await self._held_surface(caller, family, server, ident)
        return await self._require_readable(caller, family, server, item)

    async def declarations(self, caller: Any) -> dict[str, str | None]:
        """What each connector declares that the caller may read, by server.

        The text comes from the pack that the engine admitted, in one look at the catalog.
        ``None`` stands for a server without such a pack and for one that is taken out:
        only a read of the server itself says what holds for it.
        """
        _require_discover_scope(caller)
        require_delegate_scope(caller)
        return {
            str(item.server): (
                None if self._standing.out(str(item.server)) else item.declaration
            )
            for item in await self.catalog.declaring(caller)
            if await self._loadable(item, caller)
        }

    def connection_states(self, caller: Any) -> dict[str, str]:
        """The state of each connection as :meth:`status` shows it; nothing is asked."""
        _require_discover_scope(caller)
        return {
            name: str(child["state"])
            for name, child in self._health().items()
            if child.get("state")
        }

    async def _require_shown(
        self, caller: Any, family: str, server: str, item: CatalogItem | None
    ) -> None:
        """Only who could read the item learns why nobody can now (R101.43)."""
        if item is not None or not _may_know(caller, server):
            await self._require_readable(caller, family, server, item)

    async def _require_readable(
        self, caller: Any, family: str, server: str, item: CatalogItem | None
    ) -> CatalogItem:
        if (
            item is None
            or item.kind not in RELAY_KINDS[family]
            or item.server != server
            or not item.required_scopes.issubset(caller.effective_scopes)
            or not await self._loadable(item, caller)
        ):
            from arbora.api.invoke.pipeline import OperationRefused

            raise OperationRefused("NOT_FOUND", {"reason": "fleet item is unavailable"})
        return item

    async def server_refusal(self, server: str) -> str:
        """Why no request goes to this connector now; empty when it may."""
        return await self._standing.refusal_of(server)

    async def still_shown(
        self, caller: Any, family: str, server: str, ident: str
    ) -> bool:
        """Whether the engine holds the item directly before it is read."""
        item = await self._held_surface(caller, family, server, ident, shared=False)
        return item is not None

    async def _held_surface(
        self, caller: Any, family: str, server: str, ident: str, *, shared: bool = True
    ) -> CatalogItem | None:
        """The item that the caller sees, once the engine says that it holds it (R101.41)."""
        find = partial(self._surface_item, caller, family, server, ident)
        item = await find()
        found: CatalogItem | None = await self._standing.current(
            server,
            _part_of(family, ident, item),
            find,
            shared=shared,
            admit=partial(self._require_shown, caller, family, server),
        )
        return found

    async def _surface_item(
        self, caller: Any, family: str, server: str, ident: str
    ) -> CatalogItem | None:
        item = await self.catalog.get(_surface_item_id(family, server, ident), caller)
        if item is not None and item.kind == "resource_template":
            item = None
        if item is None and family == "resources":
            item = await self._template_for(caller, server, ident)
        return item

    async def _template_for(
        self, caller: Any, server: str, uri: str
    ) -> CatalogItem | None:
        """The server's admitted resource template that ``uri`` expands.

        ARBORA-FLEET-R076.1: a connector serves a skill's supporting files
        through a ``skill://<name>/{path*}`` template (fastmcp's skills
        provider), so a concrete file URI is read under that template's
        admission. A ``..`` path segment never matches.
        """
        if "/../" in f"{uri}/" or "/./" in f"{uri}/":
            return None
        templates = await self.catalog.every(caller, ("resource_template",), (server,))
        return next((t for t in templates if template_matches(t.name, uri)), None)

    async def relay_list(
        self, caller: Any, family: str, **params: Any
    ) -> dict[str, Any]:
        """List a connector's prompts or resources through the catalog.

        The result keeps each item's fleet server name and carries the
        per-connector surface report, so a missing surface reads ``not
        served``.
        """
        _require_discover_scope(caller)
        result = await self.find_tools(
            caller, kinds=RELAY_KINDS[family], browse=True, **params
        )
        for row in result["items"]:
            if family == "resources":
                row["uri"] = resource_uri(row["kind"], row["name"])
        return result

    async def relay_rows(self, caller: Any, family: str) -> list[dict[str, Any]]:
        """Every prompt or resource of the connectors that the caller may use.

        For a list whose answer is paged by the server that gives it: the rows are read
        once from one snapshot, however many they are (ARBORA-FLEET-R102).
        """
        _require_discover_scope(caller)
        items = await self.catalog.every(caller, RELAY_KINDS[family])
        return [item.public() for item in items if item.server]

    def _session_key(self, caller: Any) -> str:
        key = self._session_key_for(caller)
        if not isinstance(key, str) or not key:
            raise PermissionError("verified MCP session is required")
        return key

    async def search(self, caller: Any, **params: Any) -> dict[str, Any]:
        """Registry service contract for ``fleet.catalog.search``."""
        _require_discover_scope(caller)
        return await self.find_tools(caller, **params)

    async def list(self, caller: Any, **params: Any) -> dict[str, Any]:
        """Registry browse projection over the same filtered catalog.

        With ``summary`` set, the answer is the paged fleet census instead
        (ARBORA-FLEET-R040.3)."""
        if params.pop("summary", False):
            return await self.census(
                caller, cursor=params.get("cursor"), limit=params.get("limit", 50)
            )
        return await self.search(caller, **{**params, "browse": True})

    async def server_groups(
        self, caller: Any, servers: Iterable[str]
    ) -> dict[str, str]:
        """The connector group of each named server in one catalog read (ARBORA-FLEET-R086)."""
        _require_discover_scope(caller)
        return await self.catalog.server_groups(caller, servers)

    async def with_capability(self, caller: Any, capability: str) -> Any:
        """The caller-visible tools that declare ``capability`` (ARBORA-OPS-R065.3)."""
        _require_discover_scope(caller)
        return await self.catalog.with_capability(caller, capability)

    async def tool_set(self, caller: Any) -> dict[str, builtins.list[str]]:
        """The servers that the caller sees whole, and the single tools of the others."""
        _require_discover_scope(caller)
        counts = await self.catalog.tool_counts()
        seen = await self.catalog.tool_names(caller)
        whole = [name for name, tools in seen.items() if len(tools) == counts.get(name)]
        rest = [f"{n}/{t}" for n in sorted(seen.keys() - {*whole}) for t in seen[n]]
        return {"servers": sorted(whole), "tools": rest}

    async def tool_names(self, caller: Any) -> dict[str, builtins.list[str]]:
        """The tools that the caller sees, by server."""
        _require_discover_scope(caller)
        return await self.catalog.tool_names(caller)

    async def waiting_servers(self, caller: Any) -> builtins.list[str]:
        """The servers of the fleet that this caller may know and that serve no tool yet."""
        _require_discover_scope(caller)
        registered, endpoints = self._fleet_names()
        served = await self.catalog.tool_counts()
        waiting = sorted((registered | endpoints) - set(served))
        return [name for name in waiting if _may_know(caller, name)]

    async def catalog_item(self, caller: Any, item_id: str) -> Any:
        """One caller-visible catalog item, or ``None``."""
        _require_discover_scope(caller)
        return await self.catalog.get(item_id, caller)

    def _fleet_names(self) -> tuple[set[str], set[str]]:
        """(registered connectors, configured endpoints), each by server name.

        An unreadable registry contributes no name rather than failing the
        census; ``fleet.status`` coverage reports that state."""
        from arbora.fleet.coverage import FleetCoverageError

        try:
            registered = {entry.server for entry in self._coverage_registry()}
        except FleetCoverageError:
            registered = set()
        endpoints = {str(endpoint.name) for endpoint in self._coverage_endpoints()}
        return registered, endpoints

    async def _pack_statuses(self) -> tuple[builtins.list[str], dict[str, str]]:
        """Every fleet server name, sorted, and its pack status."""
        registered, endpoints = self._fleet_names()
        admitted = await self.catalog.tool_counts()
        unadmitted = set(self._unadmitted_servers())
        names = sorted(registered | endpoints | set(admitted))
        statuses: dict[str, str] = {}
        for name in names:
            if name in admitted and name not in unadmitted:
                statuses[name] = _served_when_read(name)
            elif name in registered or name in endpoints:
                statuses[name] = self._without_pack()
            else:
                statuses[name] = PACK_NOT_IN_FLEET
        return names, statuses

    def _shown_pack(
        self,
        name: str,
        status: str,
        rejected: Mapping[str, str],
        unadmitted: Container[str],
    ) -> str:
        """The pack status in the words of ``fleet.servers`` (ARBORA-FLEET-R095)."""
        if name in rejected:
            return f"rejected/{rejected[name]}"
        if name in unadmitted:
            return "unadmitted" if self._catalog_read() else PACK_NOT_READ
        return self._served_pack(name) if status == PACK_SERVED else status

    def _served_pack(self, name: str) -> str:
        waits = name in self._unconfirmed()
        return PACK_NOT_CONFIRMED if waits else "admitted"

    def _without_pack(self) -> str:
        """The status of a registered server that the catalog does not hold."""
        return PACK_REGISTERED_UNPUBLISHED if self._catalog_read() else PACK_NOT_READ

    def _probe_error(self, server: str) -> str | None:
        child = self._health().get(server)
        if not isinstance(child, Mapping):
            return None
        error = child.get("catalog_refresh_error") or child.get("error")
        return str(error) if error else None

    async def admitted_signature(self) -> tuple[tuple[str, int], ...]:
        """The admitted connectors with their tool counts, sorted.

        ARBORA-FLEET-R102: two reads that differ mean admission or withdrawal
        changed what the door lists, so a list-changed notice is due. It reads
        the catalog snapshot only; nothing is fetched from a connector."""
        counts = await self.catalog.tool_counts()
        unadmitted = set(self._unadmitted_servers())
        return tuple(sorted((n, c) for n, c in counts.items() if n not in unadmitted))

    async def census(
        self, caller: Any, *, cursor: str | None = None, limit: int = 50
    ) -> dict[str, Any]:
        """One page of the fleet census, by server name (ARBORA-FLEET-R040.3).

        Every registered connector appears, served or not, whatever surfaces
        it serves: a server with no prompts (or no items at all) is listed
        with those surfaces ``not served``. No items are returned."""
        _require_discover_scope(caller)
        if not 1 <= limit <= 100:
            raise ValueError("limit must be in 1..100")
        names, statuses = await self._pack_statuses()
        start = 0
        if cursor is not None:
            if cursor not in names:
                raise ValueError("catalog cursor expired")
            start = names.index(cursor) + 1
        page = names[start : start + limit]
        surfaces = await self.catalog.server_surfaces(caller, page)
        rows: builtins.list[dict[str, Any]] = []
        for name in page:
            row: dict[str, Any] = {
                "server": name,
                **surfaces[name],
                "pack_status": statuses[name],
            }
            error = self._probe_error(name)
            if error is not None:
                row["probe_error"] = error
            rows.append(row)
        more = start + limit < len(names) and bool(page)
        return {
            "items": [],
            "servers": rows,
            "next_cursor": page[-1] if more else None,
        }

    async def servers(
        self,
        caller: Any,
        *,
        query: str = "",
        cursor: str | None = None,
        limit: int = 50,
    ) -> dict[str, Any]:
        """One page of every configured fleet server (ARBORA-FLEET-R095).

        Each row: name, reachable, tool count, pack status (``admitted``,
        ``not_confirmed`` or ``rejected/<code>``, else the census status), a one-line description
        and when it was checked. ``query`` matches name and description."""
        _require_discover_scope(caller)
        if not 1 <= limit <= 100:
            raise ValueError("limit must be in 1..100")
        names, statuses = await self._server_names_and_statuses()
        counts = await self.catalog.tool_counts()
        seen = await self.catalog.tool_names(caller)
        rejected = dict(self._pack_rejections())
        unadmitted = set(self._served_unadmitted())
        checked = time.time()
        rows: builtins.list[dict[str, Any]] = []
        for name in names:
            error = self._probe_error(name)
            tools = counts.get(name, 0)
            row: dict[str, Any] = {
                "name": name,
                "reachable": error is None and tools > 0,
                "tool_count": tools,
                "pack": self._shown_pack(name, statuses[name], rejected, unadmitted),
                "description": self._server_description(tools, seen.get(name, ())),
                "last_checked": checked,
            }
            if error is not None:
                row["probe_error"] = error
            row.update(class_row(name, self._probe_for(name)))
            row.update(release_fields(name) | record_refusal(name))
            terms = query.lower().split()
            if terms and not any(
                t in f"{name} {row['description']}".lower() for t in terms
            ):
                continue
            rows.append(row)
        start = 0
        if cursor is not None:
            known = [row["name"] for row in rows]
            if cursor not in known:
                raise ValueError("catalog cursor expired")
            start = known.index(cursor) + 1
        page = rows[start : start + limit]
        more = start + limit < len(rows) and bool(page)
        return {
            "servers": page,
            "total": len(rows),
            "next_cursor": page[-1]["name"] if more else None,
        }

    async def _server_names_and_statuses(
        self,
    ) -> tuple[builtins.list[str], dict[str, str]]:
        """Every fleet server name and its pack status, registered servers included."""
        names, statuses = await self._pack_statuses()
        every = sorted({*names, *registered_names()})
        return every, {name: statuses.get(name, self._without_pack()) for name in every}

    @staticmethod
    def _server_description(tools: int, seen: Sequence[str]) -> str:
        if not tools:
            return "no tools served"
        return f"{tools} tools, e.g. {', '.join(seen[:3])}"

    async def tools(
        self,
        caller: Any,
        *,
        server: str,
        query: str = "",
        cursor: str | None = None,
        limit: int = 50,
    ) -> dict[str, Any]:
        """One page of a server's tools: name, one-line description, verb and
        input schema fingerprint (ARBORA-FLEET-R095). The full schema stays at
        ``find(op="fleet:tool:<server>/<tool>")``."""
        _require_discover_scope(caller)
        result = await self.find_tools(
            caller,
            query=query,
            kinds=("tool",),
            servers=(server,),
            browse=True,
            cursor=cursor,
            limit=limit,
        )
        rows = []
        for row in result["items"]:
            item = await self._tool_item(server, str(row["name"]))
            rows.append(
                {
                    "name": row["name"],
                    "description": _one_line(str(row.get("description") or "")),
                    "verb": _tool_verb(item),
                    "schema_fingerprint": row.get("schema_fingerprint"),
                }
            )
        if not rows and not query and cursor is None:
            raise FleetServerNotFound(
                server, (await self._pack_statuses())[1].get(server, PACK_NOT_IN_FLEET)
            )
        return {
            "server": server,
            "tools": rows,
            "next_cursor": result.get("next_cursor"),
        }

    async def server_catalog(self, caller: Any, server: str) -> dict[str, Any]:
        """One server's catalog, read from the same snapshot as the census.

        Raises :class:`FleetServerNotFound` with the pack status when the
        snapshot holds no caller-visible item for the server
        (ARBORA-FLEET-R040.3)."""
        _require_discover_scope(caller)
        await self._prime((server,))
        items: builtins.list[dict[str, Any]] = []
        cursor: str | None = None
        while True:
            page = await self.catalog.search(
                caller, servers=(server,), browse=True, cursor=cursor, limit=100
            )
            items.extend(page["items"])
            cursor = page["next_cursor"]
            if cursor is None:
                break
        if not items:
            _names, statuses = await self._pack_statuses()
            raise FleetServerNotFound(server, statuses.get(server, PACK_NOT_IN_FLEET))
        surfaces = await self.catalog.server_surfaces(caller, (server,))
        _names, statuses = await self._pack_statuses()
        return {
            "server": server,
            "tools": [row for row in items if row.get("kind") == "tool"],
            "items": items,
            **surfaces[server],
            "pack_status": statuses.get(server, PACK_SERVED),
        }

    async def load(
        self,
        caller: Any,
        items: Iterable[str],
        auto_unload: bool = False,
        evict: str | None = None,
        groups: Iterable[str] = (),
    ) -> dict[str, Any]:
        require_delegate_scope(caller)
        return await self.load_tools(
            caller,
            self._session_key(caller),
            items,
            auto_unload=auto_unload,
            evict=evict,
            groups=groups,
        )

    async def unload(self, caller: Any, **params: Any) -> dict[str, Any]:
        """Forward to ``unload_tools``; see it for the accepted
        ``items``/``servers``/``kinds``/``groups``/``all_items`` keywords."""
        require_delegate_scope(caller)
        return await self.unload_tools(caller, self._session_key(caller), **params)

    def _without_registry(self, fault: Exception) -> dict[str, Any]:
        """The block names the cause; an unreadable file is logged once per cause."""
        from arbora.fleet.coverage import FleetRegistryAbsent, nothing_compared

        detail = str(fault)
        if isinstance(fault, FleetRegistryAbsent):
            return nothing_compared(None, "registry_absent", detail)
        if detail != self._registry_warned:
            self._registry_warned = detail
            logger.warning("fleet coverage registry is unreadable: %s", detail)
        return nothing_compared(False, "registry_unreadable", detail)

    async def _coverage_block(self) -> dict[str, Any]:
        """Every registered connector against the endpoints and catalog.

        A missing or unparsable registry fails closed only in strict mode;
        the non-strict block names the unreadable state and no offenders.
        Without the file nothing is compared, which is no fault."""
        from arbora.fleet.coverage import FleetCoverageError, check_fleet_coverage

        try:
            registered = tuple(self._coverage_registry())
        except FleetCoverageError as exc:
            return self._without_registry(exc)
        endpoints = tuple(self._coverage_endpoints())
        unadmitted = tuple(self._unadmitted_servers())
        tool_counts = await self.catalog.tool_counts()
        report = check_fleet_coverage(
            registered, endpoints, tool_counts, unadmitted=unadmitted
        )
        return {
            "ok": report.ok,
            "registered": list(report.registered),
            "covered": list(report.covered),
            "missing": [dict(offender) for offender in report.missing],
            "zero_tools": list(report.zero_tools),
        }

    async def _suspended_pins(
        self, caller: Any, key: str
    ) -> builtins.list[dict[str, str]]:
        """Stored pins failing the current re-check, or passing but not loaded.

        A suspended pin stays stored and unloaded; the entry is
        ``{item_id, code}`` (ARBORA-FLEET-R059.5)."""
        store = self._pin_store
        if store is None:
            return []
        try:
            records = await store.list(caller.tenant, caller.principal)
        except Exception:
            logger.warning(
                "pin store unavailable; suspended pins cannot be listed", exc_info=True
            )
            return []
        loaded = self.sessions.loaded(key)
        pinned = self.sessions.pinned_items(key)
        suspended: list[dict[str, str]] = []
        for record in records:
            item = await self.catalog.get(record.item_id, caller)
            code: str | None = None
            if item is None or item_binding(item) != record.binding:
                code = "NOT_FOUND"
            else:
                try:
                    loadable = await self._loadable(item, caller)
                except Exception:
                    logger.warning("_suspended_pins failed", exc_info=True)
                    loadable = False
                    code = "POLICY_UNAVAILABLE"
                else:
                    code = None if loadable else "POLICY_DENIED"
            if code is None and (
                record.item_id not in loaded or record.item_id not in pinned
            ):
                code = "LOAD_CAP_EXCEEDED"
            if code is not None:
                suspended.append({"item_id": record.item_id, "code": code})
        return suspended

    async def status(self, caller: Any, servers: Iterable[str] = ()) -> dict[str, Any]:
        _require_discover_scope(caller)
        key = self._session_key_for(caller)
        snapshot: dict[str, Any] = (
            self.multiplexer_status(key)
            if key
            else {
                "children": dict(self._health()),
                "session": None,
            }
        )
        selected = set(servers)
        if selected:
            children = cast(Mapping[str, Any], snapshot["children"])
            snapshot["children"] = {
                name: state for name, state in children.items() if name in selected
            }
        if key:
            snapshot["suspended"] = await self._suspended_pins(caller, key)
        snapshot["coverage"] = await self._coverage_block()
        # The registry imports the multiplexer catalog, so the import is local.
        from arbora.fleet.release_proof import release_proofs
        from arbora.fleet.server_registry import registry_faults, removed_servers

        snapshot["registry_faults"] = registry_faults()
        snapshot["removed_from_configuration"] = list(removed_servers())
        snapshot["release_proofs"] = release_proofs()
        return snapshot

    #: ``async (caller, query, tools, role, context_budget_tokens) -> ordered item ids``
    #: of ``tools``, the ones that the caller sees: the sealed ``ToolRelevance`` record of the engine ``Decide`` (ARBORA-OPS-R866). Arbora
    #: ranks nothing locally; without one the catalog order stands.
    tool_ranker: Callable[..., Awaitable[Sequence[str]]] | None = None

    async def _engine_order(
        self, caller: Any, params: Mapping[str, Any], rows: Iterable[Mapping[str, Any]]
    ) -> Sequence[str]:
        """The engine's order of the tools among ``rows``, which the caller sees.

        No tools means nothing to rank, never the tools of the whole tenant.
        """
        tools = [str(row["id"]) for row in rows if row.get("kind") == "tool"]
        if not tools or self.tool_ranker is None:
            return []
        return await self.tool_ranker(
            caller,
            query=params["query"],
            tools=tools,
            role=params.get("role"),
            context_budget_tokens=params.get("context_budget_tokens"),
        )

    async def _in_engine_order(
        self, caller: Any, params: Mapping[str, Any], result: dict[str, Any]
    ) -> dict[str, Any]:
        """Order the items by the engine's sealed ranking; a failed call refuses."""
        from arbora.api.invoke.pipeline import OperationRefused

        try:
            order = await self._engine_order(caller, params, result["items"])
        except Exception as error:
            raise OperationRefused(
                "UNAVAILABLE", {"reason": "tool_ranking_unavailable"}
            ) from error
        rank = {item_id: index for index, item_id in enumerate(order)}
        items = sorted(
            result["items"], key=lambda row: rank.get(row.get("id"), len(rank))
        )
        # ARBORA-CATALOG-PROJECTION-R003: the result names the engine ranking
        # that ordered it, so a projection seam can refuse a query search that
        # carries no engine ranking instead of passing an unranked list off
        # as ranked. Arbora still computes no ranking: the order is the
        # engine's, unchanged.
        return {**result, "items": items, "ranking": {"source": "engine"}}

    async def _searched(self, caller: Any, params: Mapping[str, Any]) -> dict[str, Any]:
        """The catalog search, ordered by the engine ranking for a ``query`` search.

        ``role`` steers only the ranking; the catalog search never reads it."""
        search = {key: value for key, value in params.items() if key != "role"}
        result = await self.catalog.search(caller, **search)
        if params.get("query") and self.tool_ranker is not None:
            result = await self._in_engine_order(caller, params, result)
        return result

    async def find_tools(self, caller: Any, **params: Any) -> dict[str, Any]:
        """Forward to the one typed catalog search; see ``FleetCatalog.search``
        for the accepted ``query``/``kinds``/``servers``/``groups``/``browse``/
        ``cursor``/``limit``/``context_budget_tokens`` keywords and their
        validation.

        A search filtered to a few named servers first primes their live
        probe, so the items carry ``input_schema``. An unfiltered search
        never starts a fleet sweep. Each returned item the caller has pinned
        carries ``pinned: true`` (ARBORA-FLEET-R059.7)."""
        servers = params.get("servers") or ()
        if isinstance(servers, str):
            servers = (servers,)
        servers = tuple(servers)
        if 0 < len(servers) <= _MAX_PRIMED_SERVERS:
            await self._prime(servers)
        result = await self._searched(caller, params)
        key = self._session_key_for(caller)
        if key:
            pinned = self.sessions.pinned_items(key)
            if pinned:
                for row in result["items"]:
                    if row.get("id") in pinned:
                        row["pinned"] = True
        return result

    async def load_job_answer(
        self, caller: Any, answer: Mapping[str, Any]
    ) -> JobLoadResult:
        """Load the tools of one engine ``LoadSet`` answer, in its order.

        Arbora computes no ranking (ARBORA-FLEET-R037.2): the answered tools
        load until the session cap and the rest are listed as ``over_cap``. The engine
        chooses among the tools of the whole tenant. One that the caller may not see is
        neither loaded nor named, and nothing says that it was there.
        """
        from arbora.api.domain.fleet.job_loads import apply_load_set, seen_tools

        tools = await seen_tools(self.catalog, caller, answer)
        result = apply_load_set({**answer, "tools": tools}, self.sessions.cap)
        key = self._session_key_for(caller)
        if result.loaded and key:
            await self.load_tools(caller, key, result.loaded)
        return result

    def _forwarder(self, item: CatalogItem) -> Callable[..., Awaitable[Any]]:
        if item.server is None:
            raise ValueError("tool has no server")

        async def call(arguments: Mapping[str, Any], caller: Any) -> Any:
            return await self._invoke(
                "fleet.call",
                {
                    "server": item.server,
                    "tool": item.name,
                    "arguments": dict(arguments),
                },
                caller,
                "mcp",
            )

        return call

    def _loaded_result(self, item: CatalogItem) -> dict[str, Any]:
        result = item.public()
        if item.kind == "tool":
            result.update(
                {
                    "callable_as": self._native_name(item),
                    "input_schema": dict(item.schema),
                    "fallback": {
                        "verb": "act",
                        "op": "fleet.call",
                        "params": {
                            "server": item.server,
                            "tool": item.name,
                            "arguments": {},
                        },
                    },
                }
            )
        elif item.kind == "prompt":
            result["prompt_name"] = self._native_name(item)
            if item.body is not None:
                result["body"] = item.body
        elif item.kind == "resource":
            result["uri"] = self._native_name(item)
        elif item.kind == "skill":
            result["body"] = item.body
        return result

    async def _resolve_loadable_items(
        self, ids: builtins.list[str], caller: Any
    ) -> builtins.list[CatalogItem]:
        resolved: builtins.list[CatalogItem] = []
        for item_id in ids:
            item = await self.catalog.get(item_id, caller)
            if item is None or not await self._loadable(item, caller):
                raise PermissionError(f"item is unavailable for load: {item_id}")
            resolved.append(item)
        return resolved

    def _check_session_cap(
        self, session_key: str, ids: builtins.list[str], evict: str | None
    ) -> None:
        from arbora.api.invoke.pipeline import OperationRefused

        if len(ids) > self.sessions.cap:
            # One request wider than the cap — a whole connector group
            # (ARBORA-FLEET-R061) — refuses like an overflow, never as an
            # internal error. Nothing is loaded: the load is atomic.
            raise OperationRefused(
                "LOAD_CAP_EXCEEDED",
                {
                    "cap": "session",
                    "loaded_items": sorted(self.sessions.loaded(session_key)),
                },
            )
        if (
            len(set(ids) | self.sessions.loaded(session_key)) > self.sessions.cap
            and evict != "lru"
        ):
            # The state machine provides the detailed LOAD_CAP_EXCEEDED payload.
            try:
                self.sessions.load(session_key, ids, evict=evict)
            except LoadCapExceeded as exc:
                raise load_cap_refusal(exc) from exc

    def _register_native_name(self, item: CatalogItem) -> None:
        name = self._native_name(item)
        prior = self._native_ids.get(name)
        if prior is not None and prior != item.id:
            raise ValueError(f"native fleet name collision: {name}")
        self._native_ids[name] = item.id

    async def _mount_item_for_load(self, item: CatalogItem) -> None:
        if item.kind == "connector_item":
            return
        if item.kind in {"tool", "prompt", "resource", "resource_template"}:
            self._register_native_name(item)
        if item.kind == "skill":
            # A skill body is returned in the load result until a native
            # Skills-over-MCP provider is bound for this client profile.
            return
        if item.kind in {"resource", "resource_template"} and self._read_item is None:
            raise RuntimeError("governed fleet read adapter is unavailable")
        await self._mount(item, self._forwarder(item) if item.kind == "tool" else None)

    async def _group_tool_ids(
        self, caller: Any, groups: Iterable[str]
    ) -> builtins.list[str]:
        """The admitted tool ids of the named groups this caller may load.

        An unknown group yields no ids, never an error: the load then follows
        the ordinary item path with whatever the group named (ARBORA-FLEET-R061)."""
        _require_valid_groups(groups)
        if not any(True for _ in groups):
            return []
        matched = await self.catalog.group_items(caller, tuple(groups))
        ids: builtins.list[str] = []
        for item in matched:
            if await self._loadable(item, caller):
                ids.append(item.id)
        return ids

    async def load_tools(
        self,
        caller: Any,
        session_key: str,
        items: Iterable[str],
        *,
        auto_unload: bool = False,
        evict: str | None = None,
        groups: Iterable[str] = (),
    ) -> dict[str, Any]:
        require_delegate_scope(caller)
        _require_valid_groups(groups)
        groups = tuple(groups)
        ids = list(dict.fromkeys(items))
        if not ids and not groups:
            raise ValueError("load expects 1..256 item ids")
        group_ids = await self._group_tool_ids(caller, groups)
        if group_ids:
            ids = list(dict.fromkeys([*ids, *group_ids]))
        if not ids:
            # An unknown group yields an empty result, never an error
            # (ARBORA-FLEET-R061).
            return {
                "items": [],
                "loaded": [],
                "evicted": [],
                "session_total": len(self.sessions.loaded(session_key)),
                "notification_sent": True,
            }
        if len(ids) > 256:
            raise ValueError("load expects 1..256 item ids")
        resolved = await self._resolve_loadable_items(ids, caller)
        self._check_session_cap(session_key, ids, evict)
        for item in resolved:
            await self._mount_item_for_load(item)
        try:
            state = self.sessions.load(
                session_key,
                ids,
                evict=evict,
                auto_unload=auto_unload,
                bindings={item.id: item_binding(item) for item in resolved},
            )
        except LoadCapExceeded as exc:
            raise load_cap_refusal(exc) from exc
        changed = bool(state["evicted"]) or bool(ids)
        sent = await self._notify(session_key) if changed else True
        self.sessions.notification(session_key, sent)
        await self._record_loaded_tools(caller, resolved)
        return {
            "items": [self._loaded_result(item) for item in resolved],
            **state,
            "notification_sent": sent,
        }

    async def _record_loaded_tools(
        self, caller: Any, resolved: Sequence[CatalogItem]
    ) -> None:
        """Tell the recorder which tools a load made visible; a failure never fails the load."""
        tools = [
            {
                "server": item.server,
                "tool": item.name,
                "schema_digest": "sha256:" + _schema_digest(item),
            }
            for item in resolved
            if item.kind == "tool" and item.server
        ]
        if not tools or self._tool_recorder is None:
            return
        try:
            await self._tool_recorder(caller, tools)
        except Exception:  # recording is best effort
            logger.warning("workstream tool recording failed", exc_info=True)

    async def unload_tools(
        self,
        caller: Any,
        session_key: str,
        *,
        items: Iterable[str] = (),
        servers: Iterable[str] = (),
        kinds: Iterable[ItemKind] = (),
        groups: Iterable[str] = (),
        all_items: bool = False,
        include_pinned: bool = False,
    ) -> dict[str, Any]:
        require_delegate_scope(caller)
        _require_valid_groups(groups)
        pinned = self.sessions.pinned_items(session_key)
        loaded = self.sessions.retractable(session_key)
        explicit = set(items)
        # An explicit item always unloads, pin included (R059.2).
        targets = explicit & (loaded | pinned)
        server_filter, kind_filter, group_filter = set(servers), set(kinds), set(groups)
        skipped_pinned: set[str] = set()
        if all_items or server_filter or kind_filter or group_filter:
            # The selectors cover the loaded items, and the pinned ones
            # always appear as candidates so the pin can name what it
            # withholds.
            candidates = loaded | pinned
            for item_id in candidates:
                item = await self.catalog.get(item_id, caller)
                if item is None:
                    continue
                if not (
                    all_items
                    or item.server in server_filter
                    or item.kind in kind_filter
                    or (group_filter and item.group in group_filter)
                ):
                    continue
                if item_id in pinned and not include_pinned and item_id not in explicit:
                    # The pin withholds the item; name it, never unload it.
                    skipped_pinned.add(item_id)
                    continue
                targets.add(item_id)
        # An explicit unload of a pinned item ends the pin durably, too: the
        # next session must not restore what the caller explicitly dropped.
        # A store failure refuses before the live session changes (R059.2).
        store = self._pin_store
        if store is not None and targets & pinned:
            try:
                for item_id in targets & pinned:
                    await store.delete(caller.tenant, caller.principal, item_id)
            except Exception:
                logger.warning("unload_tools failed", exc_info=True)
                from arbora.api.invoke.pipeline import OperationRefused

                raise OperationRefused(
                    "UNAVAILABLE", {"reason": "the pin store is unavailable"}
                ) from None
        removed = self.sessions.unload(session_key, targets)
        sent = await self._notify(session_key) if removed else True
        self.sessions.notification(session_key, sent)
        return {
            "unloaded": removed,
            "skipped_pinned": sorted(skipped_pinned),
            "notification_sent": sent,
            "session_total": len(self.sessions.loaded(session_key)),
        }

    async def redeliver_pending(self, session_key: str) -> bool:
        """Resend on the next request for clients that missed list_changed."""
        self.sessions.requested(session_key)
        if not self.sessions.status(session_key)["list_changed_pending"]:
            return True
        sent = await self._notify(session_key)
        self.sessions.redelivered(session_key, sent)
        return sent

    async def revoke_invisible(
        self, caller: Any, session_key: str
    ) -> builtins.list[str]:
        """Drop loaded items whose discovery/load policy changed."""
        removed: builtins.list[str] = []
        for item_id in self.sessions.retractable(session_key):
            item = await self.catalog.get(item_id, caller)
            if (
                item is None
                or self.sessions.binding(session_key, item_id) != item_binding(item)
                or not await self._loadable(item, caller)
            ):
                removed.append(item_id)
        if removed:
            self.sessions.unload(session_key, removed)
            self.sessions.notification(session_key, await self._notify(session_key))
        return sorted(removed)

    async def invalidate_policy_revision(
        self, _revision: str
    ) -> dict[str, builtins.list[str]]:
        """Drop every loaded grant when the PDP revision changes.

        A revision callback has no request caller and cannot safely re-evaluate
        another session's principal. That session may explicitly load again
        under its new policy on its next request.
        """
        removed_by_session: dict[str, builtins.list[str]] = {}
        for key in self.sessions.active_keys():
            removed = self.sessions.unload(key, self.sessions.retractable(key))
            if not removed:
                continue
            removed_by_session[key] = removed
        for key in removed_by_session:
            sent = await self._notify(key)
            self.sessions.notification(key, sent)
        return removed_by_session

    def dispatchable(self, session_key: str, item_id: str) -> bool:
        return self._native_ids.get(item_id) in self.sessions.loaded(session_key)

    def catalog_id_for_native(self, name: str) -> str | None:
        return self._native_ids.get(name)

    async def read_loaded_item(
        self,
        caller: Any,
        session_key: str,
        item_id: str,
        params: Mapping[str, Any],
    ) -> Any:
        """Render one loaded non-tool item under fresh caller policy."""
        require_delegate_scope(caller)
        if item_id not in self.sessions.loaded(session_key):
            raise PermissionError("item is not loaded in this session")
        item = await self.catalog.get(item_id, caller)
        if item is None or not await self._loadable(item, caller):
            raise PermissionError("item is unavailable")
        if item.kind in {"prompt", "skill"} and item.body is not None:
            return item.body
        if item.kind not in {"prompt", "resource", "resource_template"}:
            raise ValueError("item has no read surface")
        if self._read_item is None:
            raise RuntimeError("governed fleet read adapter is unavailable")
        return await self._read_item(item, params, caller)

    def multiplexer_status(self, session_key: str) -> dict[str, Any]:
        return {
            "children": dict(self._health()),
            "session": self.sessions.status(session_key),
        }
