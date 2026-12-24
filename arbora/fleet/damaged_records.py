"""What damaged records of the engine catalog keep from being served (ARBORA-FLEET-R051.3).

A damaged record never makes a rule milder. Without a readable server record nobody knows
which scopes and which identity a connector needs, so the connector is not served at all.
Without a readable tool record nobody knows what the tool was declared to do, so each call
of it asks a person.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any

from arbora.api.domain.fleet.catalog_faults import SkippedComponent
from arbora.fleet.catalog_items import CatalogItem
from arbora.fleet.release_proof import (
    EFFECT_ORDER,
    PackEffects,
    configured_view,
    recorded_effects,
    with_known_effect,
)

__all__ = ["DamagedRecords", "nameless", "note_damaged", "raised"]

#: The effect of a tool that nobody declared.
_UNDECLARED = "destructive"
_NONE: Mapping[str, str] = MappingProxyType({})


def _claims(snapshot: Any) -> list[SkippedComponent]:
    """The records of connector packs that this read left out."""
    return [r for r in getattr(snapshot, "skipped", ()) if not r.foreign]


def nameless(snapshot: Any) -> bool:
    """Whether the server record of a connector that nobody can name was left out."""
    return any(r.kind == "mcp_server" and not r.connector for r in _claims(snapshot))


@dataclass(slots=True)
class DamagedRecords:
    """The damaged records of one read."""

    #: The connectors that are not served, each with the reason.
    out: dict[str, str] = field(default_factory=dict)
    #: The names of the damaged tool records of each connector; ``""`` for a name or a
    #: connector that can not be read.
    tools: dict[str, set[str]] = field(default_factory=dict)
    #: Every connector with a damaged record of any kind.
    connectors: set[str] = field(default_factory=set)

    @classmethod
    def of(cls, snapshot: Any) -> DamagedRecords:
        found = cls()
        for record in _claims(snapshot):
            found.connectors.add(record.connector)
            if record.kind == "mcp_server":
                found.take_out(record.connector, record.reason)
            elif record.kind == "tool":
                found.tools.setdefault(record.connector, set()).add(record.name)
        return found

    def take_out(self, connector: str, reason: str) -> None:
        self.connectors.add(connector)
        self.out.setdefault(connector, reason)

    def asking(
        self, merged: dict[str, CatalogItem], good: Iterable[CatalogItem]
    ) -> PackEffects:
        """Let each tool without a readable record ask; return the effects that count.

        A stricter effect that arbora has recorded for the tool still counts.
        """
        if not self.tools:
            return {}
        sound, recorded = {item.id for item in good}, recorded_effects()
        asking: dict[str, dict[str, str]] = {}
        for item_id, item in merged.items():
            if item.kind != "tool" or not self._damaged(item, item_id in sound):
                continue
            server = str(item.server)
            known = recorded.get(server, _NONE).get(item.name, _UNDECLARED)
            effect = max(_UNDECLARED, known, key=EFFECT_ORDER.index)
            asking.setdefault(server, {})[item.name] = effect
            merged[item_id] = with_known_effect(item, {server: asking[server]})
        return asking

    def _damaged(self, item: CatalogItem, sound: bool) -> bool:
        """A name that can not be read may be any tool without a sound record."""
        names = self.tools.get(item.server or "", set())
        unread = "" in names or "" in self.tools
        return item.name in names or (unread and not sound)


def raised(packs: PackEffects, asking: PackEffects) -> PackEffects:
    """The effects of the packs with those of the tools that ask."""
    return {**packs, **{n: {**packs.get(n, _NONE), **e} for n, e in asking.items()}}


def note_damaged(found: DamagedRecords) -> None:
    """Keep what the status, a direct call and the records have to know."""
    view = configured_view()
    if view is not None:
        view.damaged = dict(found.out)
        view.damaged_packs = frozenset(found.connectors)
