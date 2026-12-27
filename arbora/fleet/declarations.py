"""The data-source declaration each connector serves at ``connector://resources``.

ARBORA-FLEET-R041.13: onboarding captures the declaration over MCP and keeps
it here. Nothing reads a connector manifest, a source-presets file or an
ingest-sources file; the served declaration is the only source of a
connector's record-type mappings.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import threading
from collections import OrderedDict
from collections.abc import Callable, Collection, Mapping
from types import MappingProxyType
from typing import Any, TypedDict

from scion_sdk.manifest.resource_descriptor import RESOURCES_URI
from scion_sdk.mcp.declared_effects import CONSEQUENCE_VALUES, EFFECT_VALUES

from arbora.access.rights_tools import Changes, changes_of
from arbora.fleet.program_arguments import carries_program

logger = logging.getLogger(__name__)

__all__ = [
    "RESOURCES_URI",
    "Declarations",
    "KnownBodies",
    "entry_bytes",
    "holds_secrets",
    "names_secrets",
    "pack_declaration",
    "parse_declaration",
    "tool_consequences",
    "tool_effects",
    "tool_facts",
    "tool_statements",
    "tools_without_program",
]


class KnownBodies:
    """The bodies of captured packs by their digest, so the catalog read asks for none.

    A digest names exactly one content, so a body from here equals the engine's. The
    bound keeps the newest bodies; one that is missing is read from the engine.
    """

    def __init__(self, max_bytes: int = 64 * 1024 * 1024) -> None:
        self._max_bytes = max_bytes
        self._size = 0
        self._lock = threading.Lock()
        self._bodies: OrderedDict[str, bytes] = OrderedDict()

    def keep(self, archive: Any) -> None:
        """Keep every body of one captured pack; a damaged one is left out."""
        for entry in (archive.server, *archive.entries):
            with contextlib.suppress(ValueError, TypeError, AttributeError):
                # Its bytes were just checked against the digest of the section.
                self._keep(str(entry.body.sha256), entry_bytes(archive, entry))

    def put(self, body: bytes) -> str:
        """Keep one body under the digest of its own bytes, which is returned."""
        return self._keep(hashlib.sha256(body).hexdigest(), body)

    def _keep(self, hexdigest: str, body: bytes) -> str:
        digest = f"sha256:{hexdigest}"
        with self._lock:
            if digest not in self._bodies:
                self._size += len(body)
            self._bodies[digest] = body
            self._bodies.move_to_end(digest)
            while self._size > self._max_bytes:
                self._size -= len(self._bodies.popitem(last=False)[1])
        return digest

    def get(self, digest: str) -> bytes | None:
        with self._lock:
            return self._bodies.get(digest)


def entry_bytes(archive: Any, entry: Any) -> bytes:
    """The bytes of one captured pack entry's body, read from its archive.

    A captured ConnectorPack (scion-sdk 0.5) holds every body in one
    archive blob; ``entry.body`` is the ``PackSection`` (offset, length,
    sha256) that locates it. A section outside the archive or whose bytes do
    not hash to its digest is refused, never read as content.
    """
    section = entry.body
    data = archive.data
    start, length = int(section.offset), int(section.length)
    if start < 0 or length < 0 or start + length > len(data):
        raise ValueError(f"{entry.uri}: body section lies outside the archive")
    body = bytes(data[start : start + length])
    if hashlib.sha256(body).hexdigest() != str(section.sha256):
        raise ValueError(f"{entry.uri}: body section digest mismatch")
    return body


def tool_effects(entries: Any) -> dict[str, str]:
    """The effect class of each tool entry, from its imported pack annotations.

    The pack's own hints are the only declaration: a tool is ``read_only`` when it
    declares so and does not also declare itself destructive, and ``irreversible`` for
    every other tool. The pack carries no field that can declare a recoverable
    disruption, so none is derived: a connector cannot claim the playbook exemption
    until the pack vocabulary names it.
    """
    from medulla.generated.connector_pack import PackEntryKind

    effects: dict[str, str] = {}
    for entry in entries:
        if getattr(entry, "kind", None) != PackEntryKind.TOOL:
            continue
        hints = getattr(entry, "annotations", None)
        read_only = getattr(hints, "read_only_hint", None) is True
        destructive = getattr(hints, "destructive_hint", None) is True
        effects[str(entry.name)] = (
            "read_only" if read_only and not destructive else "irreversible"
        )
    return effects


def names_secrets(sensitive: Any) -> bool:
    """Whether a tool says that its answers can hold secrets (``scion/sensitive``)."""
    return isinstance(sensitive, list) and "secrets" in sensitive


def holds_secrets(archive: Any) -> bool:
    """Whether a tool of the pack says that its system holds secrets."""
    from medulla.generated.connector_pack import PackEntryKind

    tools = [entry for entry in archive.entries if entry.kind == PackEntryKind.TOOL]
    return any(
        names_secrets(json.loads(entry_bytes(archive, entry)).get("sensitive"))
        for entry in tools
    )


def _changes_a_credential(tool: str, said: Mapping[str, tuple[str, ...]]) -> bool:
    if tool in said:
        return "credentials" in said[tool]
    return changes_of(tool) is Changes.RIGHTS


def tool_statements(archive: Any) -> dict[str, str]:
    """The effect that the body of each tool states: read, write or destructive.

    An empty text says that the connector states that nobody settled it. A tool of a pack
    from before that statement, or one that is only passed on, is left out.
    """
    said = {
        str(getattr(entry, "name", "")): _stated(_tool_body(archive, entry))
        for entry in archive.entries
    }
    return {name: found for name, found in said.items() if found is not None}


def _stated(body: Mapping[str, Any]) -> str | None:
    if "effect_unresolved" in body:
        return ""
    effect = body.get("effect")
    return effect if isinstance(effect, str) and effect in EFFECT_VALUES else None


def tools_without_program(archive: Any) -> frozenset[str]:
    """The tools none of whose arguments is a text that is carried out."""
    bodies = {
        str(getattr(entry, "name", "")): _tool_body(archive, entry)
        for entry in archive.entries
    }
    return frozenset(
        name
        for name, body in bodies.items()
        if body and not carries_program(body.get("input_schema"))
    )


def _tool_body(archive: Any, entry: Any) -> Mapping[str, Any]:
    """The body of an own tool; empty for another entry and for one nobody can read."""
    from medulla.generated.connector_pack import PackEntryKind

    if getattr(entry, "kind", None) != PackEntryKind.TOOL:
        return {}
    try:
        body = json.loads(entry_bytes(archive, entry))
    except (ValueError, TypeError, AttributeError):
        return {}
    own = isinstance(body, dict) and "scion/upstream" not in body
    return body if own else {}


def tool_consequences(archive: Any) -> dict[str, tuple[str, ...]]:
    """What each tool of a pack says that its calls lead to; an empty tuple: nothing.

    A tool that says nothing, says it in no readable way, or is only passed on from
    another server is left out.
    """
    said = {
        str(getattr(entry, "name", "")): _consequences(archive, entry)
        for entry in archive.entries
    }
    return {name: found for name, found in said.items() if found is not None}


def _consequences(archive: Any, entry: Any) -> tuple[str, ...] | None:
    found = _tool_body(archive, entry).get("consequences")
    if not isinstance(found, list) or not CONSEQUENCE_VALUES.issuperset(
        map(str, found)
    ):
        return None
    return tuple(map(str, found))


class ToolFacts(TypedDict):
    """What a pack says about its tools, as :meth:`Declarations.take_over` keeps it."""

    effects: dict[str, str]
    consequences: dict[str, tuple[str, ...]]
    stated: dict[str, str]
    plain: frozenset[str]


def tool_facts(archive: Any) -> ToolFacts:
    """Everything that the judgement of a call reads from one admitted pack."""
    return {
        "effects": tool_effects(archive.entries),
        "consequences": tool_consequences(archive),
        "stated": tool_statements(archive),
        "plain": tools_without_program(archive),
    }


def parse_declaration(body: str | bytes) -> Mapping[str, Any]:
    """The JSON object a connector served at ``connector://resources``."""
    value = json.loads(body)
    if not isinstance(value, dict):
        raise ValueError("connector://resources must be a JSON object")
    return value


def pack_declaration(connector: str, pack: Any) -> Mapping[str, Any] | None:
    """The pack's ``connector://resources`` declaration, when it has a readable one."""

    for entry in pack.archive.entries:
        if str(getattr(entry, "uri", "")) == RESOURCES_URI:
            try:
                return parse_declaration(entry_bytes(pack.archive, entry))
            except (ValueError, TypeError) as exc:
                logger.warning("%s: unreadable %s: %s", connector, RESOURCES_URI, exc)
            break
    return None


class Declarations:
    """The latest captured declaration per connector, for one fleet (ARBORA-HOST-R039.2)."""

    __slots__ = (
        "_consequences",
        "_declarations",
        "_deployed",
        "_evidence",
        "_lock",
        "_refused_standing",
        "_sealed",
        "_plain",
        "_stated",
        "_tool_effects",
        "being_read",
        "operator_choices",
    )

    def __init__(self) -> None:
        self._tool_effects: dict[str, dict[str, str]] = {}
        self._consequences: dict[str, Mapping[str, tuple[str, ...]]] = {}
        #: The connectors whose pack says that their system holds secrets.
        self._sealed: set[str] = set()
        self._stated: dict[str, Mapping[str, str]] = {}
        #: The tools that take no text which their program would carry out.
        self._plain: dict[str, frozenset[str]] = {}
        #: The operator's chosen provider per sensitive capability (ARBORA-FLEET-R126);
        #: composition sets it to read ``capability_providers`` from the live config.
        self.operator_choices: Callable[[], Mapping[str, str]] = dict
        #: Whether a pass still works on this connector; the onboarding service sets it.
        self.being_read: Callable[[str], bool] = lambda _connector: False
        self._declarations: dict[str, Mapping[str, Any]] = {}
        self._deployed: dict[str, Any] = {}
        #: The release evidence under which each pack was read.
        self._evidence: dict[str, str] = {}
        #: Tools whose connector took no approval that was given beforehand.
        self._refused_standing: set[tuple[str, str]] = set()
        self._lock = threading.Lock()

    def refuse_standing(self, connector: str, tool: str) -> None:
        """The running connector wants a person to look at each call of ``tool``."""
        with self._lock:
            self._refused_standing.add((connector, tool))

    def _forget_refusals(self, connector: str) -> None:
        kept = {item for item in self._refused_standing if item[0] != connector}
        self._refused_standing = kept

    def takes_standing(self, connector: str, tool: str) -> bool:
        """Whether nothing said yet that a person has to look at the call."""
        with self._lock:
            return (connector, tool) not in self._refused_standing

    def remember(self, connector: str, declaration: Mapping[str, Any] | None) -> None:
        """Keep the latest captured declaration; ``None`` forgets it."""
        with self._lock:
            if declaration is None:
                self._declarations.pop(connector, None)
            else:
                self._declarations[connector] = declaration

    def remember_tool_effects(
        self, connector: str, effects: Mapping[str, str] | None
    ) -> None:
        """Keep the effect class each tool of the connector's pack declares."""
        with self._lock:
            if effects is None:
                self._tool_effects.pop(connector, None)
            else:
                self._tool_effects[connector] = dict(effects)

    def effect_class(self, connector: str, tool: str) -> str | None:
        """The declared effect class of one tool, or ``None`` when none is declared.

        Only a connector whose pack the engine admitted declares anything: an
        unadmitted server's claim binds nothing. This is the ``tool_declarations``
        service the execution door reads (ARBORA-OPS-R070.2).
        """
        with self._lock:
            if connector not in self._deployed:
                return None
            return self._tool_effects.get(connector, {}).get(tool)

    def take_over(
        self,
        connector: str,
        *,
        deployed: Any,
        declaration: Mapping[str, Any] | None,
        effects: Mapping[str, str],
        consequences: Mapping[str, tuple[str, ...]] = MappingProxyType({}),
        stated: Mapping[str, str] = MappingProxyType({}),
        plain: Collection[str] = (),
        evidence: str = "",
        sealed: bool = False,
    ) -> None:
        """Keep a pack the engine admitted: what is deployed and what it declares.

        One step, so no call sees the new pack with the effects of the one before
        (ARBORA-FLEET-R123). ``evidence`` is that of the release the pack was read from.
        """
        with self._lock:
            self._deployed[connector] = deployed
            self._evidence[connector] = evidence
            self._tool_effects[connector] = dict(effects)
            self._consequences[connector] = dict(consequences)
            self._note_sealed(connector, sealed)
            self._stated[connector] = dict(stated)
            self._plain[connector] = frozenset(plain)
            self._forget_refusals(connector)
            self._declarations.pop(connector, None)
            if declaration is not None:
                self._declarations[connector] = declaration

    def _note_sealed(self, connector: str, sealed: bool) -> None:
        note = self._sealed.add if sealed else self._sealed.discard
        note(connector)

    def stated_effect(self, connector: str, tool: str) -> str | None:
        """The effect that the admitted pack states for ``tool`` (ARBORA-OPS-R867.24)."""
        with self._lock:
            return self._stated.get(connector, {}).get(tool)

    def takes_no_program(self, connector: str, tool: str) -> bool:
        """Whether the admitted pack shows that no argument of ``tool`` is carried out."""
        with self._lock:
            return tool in self._plain.get(connector, ())

    def consequences_of(self, connector: str, tool: str) -> tuple[str, ...] | None:
        """What the admitted pack says that calls of ``tool`` lead to; else ``None``."""
        with self._lock:
            return self._consequences.get(connector, {}).get(tool)

    def changing_credentials(self) -> tuple[str, ...]:
        """The connectors that make or change a credential and do not say more of it.

        One of their tools does, by its pack or by the table of known tools, and no tool
        says that its system holds secrets.
        """
        with self._lock:
            return tuple(
                name
                for name, tools in self._tool_effects.items()
                if name not in self._sealed
                and any(
                    _changes_a_credential(tool, self._consequences.get(name, {}))
                    for tool in tools
                )
            )

    def names_money(self, connector: str) -> bool:
        """Whether the admitted pack says of any tool that it leads to spending money."""
        with self._lock:
            said = self._consequences.get(connector, {}).values()
            return any("money" in each for each in said)

    def tools_of(self, connector: str) -> tuple[str, ...]:
        """The tools that the latest pack of the connector names."""
        with self._lock:
            return tuple(self._tool_effects.get(connector, {}))

    def remember_deployed(self, connector: str, deployed: Any) -> None:
        """Keep the pack revision, digest and tool fingerprints onboarding deployed."""
        with self._lock:
            self._deployed[connector] = deployed

    def forget(self, connector: str) -> None:
        """Drop everything held for a removed connector: its declaration and its pack.

        ARBORA-FLEET-R123. Nothing else is touched, so the other connectors keep
        serving; a capability only that connector provided answers the typed
        ``NO_PROVIDER`` from then on.
        """
        with self._lock:
            self._declarations.pop(connector, None)
            self._deployed.pop(connector, None)
            self._evidence.pop(connector, None)
            self._tool_effects.pop(connector, None)
            self._consequences.pop(connector, None)
            self._sealed.discard(connector)
            self._stated.pop(connector, None)
            self._plain.pop(connector, None)
            self._forget_refusals(connector)

    def evidence_of(self, connector: str) -> str:
        """The release evidence that the held pack was read under; empty without one."""
        with self._lock:
            return self._evidence.get(connector, "")

    def deployed_pack(self, connector: str) -> Any | None:
        """The ``DeployedPack`` onboarding recorded for ``connector``, if any."""
        with self._lock:
            return self._deployed.get(connector)

    def connectors(self) -> tuple[str, ...]:
        """The connectors whose declaration is held now, by name."""
        with self._lock:
            return tuple(sorted(self._declarations))

    def declaration_of(self, connector: str) -> Mapping[str, Any] | None:
        with self._lock:
            return self._declarations.get(connector)

    def declared_mapping(
        self, connector: str, record_type: str
    ) -> Mapping[str, Any] | None:
        """The ontology mapping the connector declares for ``record_type``.

        Returns ``None`` when the connector declares no such mapping. Callers
        distinguish "not captured yet" with :meth:`declaration_of`.
        """
        declaration = self.declaration_of(connector)
        mappings = (declaration or {}).get("schema_mappings") or {}
        found = mappings.get(record_type)
        return found if isinstance(found, Mapping) else None
