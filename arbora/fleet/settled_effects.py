"""The effects that count while the pack of a connector is not through (ARBORA-FLEET-R101.37).

A pack is in the engine before its catalog is stored and its last check has passed. Until
then it may make a call stricter, never milder: the effects of the pack before it still
count, and a tool that only the new pack knows asks. What the server itself declared when
it was last probed counts too, because the engine catalog can be older than the proof.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from arbora.fleet.catalog_items import CatalogItem
from arbora.fleet.release_proof import (
    EFFECT_ORDER,
    PackEffects,
    configured_view,
    declared_effects,
    is_proven,
    recorded_effects,
    tool_effect,
    waits_for_its_pack,
)

if TYPE_CHECKING:
    from arbora.fleet.configured_fleet import ConfiguredView

__all__ = [
    "ask_until_settled",
    "counted_effects",
    "hold_effects",
    "is_settled",
    "note_shown",
    "settle_effects",
    "with_settled_effects",
]

_Effects = Mapping[str, str]


def hold_effects(connector: str) -> None:
    """Keep the effects of the present pack, before another one is imported."""
    view = configured_view()
    if view is None:
        return
    present = view.pack_effects.get(connector)
    if present is None:  # its first pack: until now it ran as it declared itself
        present = dict(view.live_effects.get(connector, {}))
        view.held_effects.setdefault(connector, present)
    elif connector in view.settled:
        view.held_effects[connector] = present
    view.settled.discard(connector)
    view.settled_pack.pop(connector, None)
    view.shown.discard(connector)


def note_shown(connectors: Iterable[str]) -> None:
    """A read of the engine catalog held the present packs of these connectors."""
    view = configured_view()
    if view is not None:
        view.shown.update(connectors)


def is_settled(connector: str) -> bool:
    """Whether the effects of its present pack count, and not those before it."""
    view = configured_view()
    return view is None or connector in view.settled


def settle_effects(
    connector: str, evidence: str | None = None, pack_digest: str = ""
) -> None:
    """The pack is through: from now on its own effects count.

    ``evidence`` is the release that the pack came from; without it, the proven one.
    ``pack_digest`` is the digest under which the engine holds the pack.
    """
    view = configured_view()
    if view is None:
        return
    view.settled_pack[connector] = pack_digest
    if _settles(view, connector, evidence):
        view.settled.add(connector)
        view.held_effects.pop(connector, None)
        view.proof_mark = object()


def _settles(view: ConfiguredView, connector: str, evidence: str | None) -> bool:
    """Note the release of the pack; whether anything is new."""
    release = view.proven_evidence(connector) if evidence is None else evidence
    known = connector in view.settled and view.settled_release.get(connector) == release
    view.settled_release[connector] = release
    return not known


def counted_effects(connector: str, info: Mapping[str, Any]) -> dict[str, str]:
    """The effects in the answer to one person, while they count beside the pack."""
    if is_proven(connector, info) and not waits_for_its_pack(connector):
        return {}
    return declared_effects(info)


def ask_until_settled(
    merged: dict[str, CatalogItem], asks_alone: Callable[[str], bool]
) -> None:
    """Judge proven connectors that answer each person at the call, until their pack is in.

    What such a connector declares is kept for nobody else, so the new release can be
    stricter than the pack before it without a trace in the catalog for everybody.
    """
    servers = {str(item.server) for item in merged.values() if item.kind == "tool"}
    waits = {name for name in servers if waits_for_its_pack(name) and asks_alone(name)}
    for item_id, item in merged.items() if waits else ():
        if item.kind != "tool" or item.server not in waits:
            continue
        pack = tool_effect(item)
        shown = max(pack, "destructive", key=EFFECT_ORDER.index)
        merged[item_id] = replace(item, effect_override=shown, unproven_floor=pack)


def with_settled_effects(
    merged: dict[str, CatalogItem], packs: PackEffects
) -> PackEffects:
    """Give each tool in ``merged`` the effect that counts now; return those of the packs."""
    view = configured_view()
    if view is None:
        return packs
    before = {**recorded_effects(), **view.held_effects}
    known = {
        name: _strictest(effects, _floor(view, name, before))
        for name, effects in packs.items()
    }
    # A kept answer of the server can be older than the pack, so it never makes it milder.
    _apply(merged, known)
    _apply(merged, _declared(view, known))
    return known


def _floor(view: ConfiguredView, name: str, before: PackEffects) -> _Effects | None:
    """The effects that still count beside those of the pack; ``None`` for none.

    Without any trace of what counted before, nothing did, and every tool asks.
    """
    if name in view.settled or view.get(name) is None:
        return None
    return before.get(name, {})


def _strictest(effects: _Effects, floor: _Effects | None) -> _Effects:
    if floor is None or floor == effects:
        return effects
    # A tool that the pack before did not know asks.
    return {
        tool: max(effect, floor.get(tool, "destructive"), key=EFFECT_ORDER.index)
        for tool, effect in effects.items()
    }


def _declared(view: ConfiguredView, known: PackEffects) -> PackEffects:
    """What proven servers declare; it is dropped once their packs are as strict."""
    found: dict[str, _Effects] = {}
    waiting = set(filter(waits_for_its_pack, known))
    told = waiting | (view.live_effects.keys() & known.keys())
    # The merge of the unproven connectors does this for them itself.
    for name in filter(view.proven_evidence, told):
        live = _stated(view, name, known[name], waits=name in waiting)
        if _is_stricter(live, known[name]):
            found[name] = live
    for name in told - waiting - found.keys():
        _forget_declared(view, name)
    return found


def _is_stricter(live: _Effects, pack: _Effects) -> bool:
    return any(_milder(pack[tool], live[tool]) for tool in pack)


def _forget_declared(view: ConfiguredView, name: str) -> None:
    """The pack says the same; what another release than the proven one said stays."""
    proven = view.proven_evidence(name)
    if all((proven, view.served.get(name) == proven)):
        del view.live_effects[name]


def _stated(
    view: ConfiguredView, name: str, pack: _Effects, *, waits: bool
) -> _Effects:
    """What the server states for the tools of its pack.

    A tool that it does not state asks while the pack is of another release: that pack
    knew the tool of the release before (ARBORA-FLEET-R101.52).
    """
    live, unstated = view.live_effects.get(name, {}), ("read", "destructive")[waits]
    return {tool: live.get(tool, unstated) for tool in pack}


def _milder(left: str, right: str) -> bool:
    return EFFECT_ORDER.index(left) < EFFECT_ORDER.index(right)


def _apply(merged: dict[str, CatalogItem], effects: PackEffects) -> None:
    """Raise the tools of these connectors to at least these effects."""
    for item_id, item in merged.items() if effects else ():
        if item.kind != "tool" or item.server not in effects:
            continue
        own = tool_effect(item)
        counts = effects[str(item.server)].get(item.name, "read")
        if _milder(own, counts):
            merged[item_id] = replace(item, effect_override=counts)
