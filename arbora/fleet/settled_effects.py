"""The effects that count while the pack of a connector is not through (ARBORA-FLEET-R101.37).

A pack is in the engine before its catalog is stored and its last check has passed. Until
then it may make a call stricter, never milder: the effects of the pack before it still
count, and a tool that only the new pack knows asks. What the server itself declared when
it was last probed counts too, because the engine catalog can be older than the proof.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from typing import TYPE_CHECKING

from arbora.fleet.catalog_items import CatalogItem
from arbora.fleet.release_proof import (
    EFFECT_ORDER,
    PackEffects,
    configured_view,
    recorded_effects,
    tool_effect,
)

if TYPE_CHECKING:
    from arbora.fleet.configured_fleet import ConfiguredView

__all__ = ["hold_effects", "settle_effects", "with_settled_effects"]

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


def settle_effects(connector: str) -> None:
    """The pack is through: from now on its own effects count."""
    view = configured_view()
    if view is not None and connector not in view.settled:
        view.settled.add(connector)
        view.held_effects.pop(connector, None)
        view.proof_mark = object()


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
    for name in view.live_effects.keys() & known.keys():
        if not view.proven_evidence(name):
            continue  # the merge of the unproven connectors does this itself
        live, pack = view.live_effects[name], known[name]
        if any(_milder(pack[tool], live.get(tool, "read")) for tool in pack):
            found[name] = live
        else:
            del view.live_effects[name]
    return found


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
