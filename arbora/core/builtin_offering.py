"""A built-in agent is offered exactly when its capabilities have providers.

ARBORA-BUILTIN-R017. A built-in agent declares the capability classes it needs
(``requires``), never a connector name. A class names the capability id with
hyphens as underscores (``image-gen`` is ``image_gen``); a connector provides it
by declaring that id in its pack, and the capability binder
(``arbora.core.capability_binding``) resolves the admitted providers. The agent
is offered when every class has at least one admitted provider; otherwise it is
not offered and the missing classes are named.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from arbora.builtin_agents.catalog import BuiltinAgentSpec
from arbora.core.capability_binding import CapabilityBinder, DeclarationSource

__all__ = ["Offering", "capability_id", "offerings"]


def capability_id(requirement: str) -> str:
    """The capability id a connector declares for one requirement class."""
    return requirement.replace("-", "_")


@dataclass(frozen=True, slots=True)
class Offering:
    agent_id: str
    offered: bool
    missing: tuple[str, ...]


def offerings(
    specs: Iterable[BuiltinAgentSpec], declarations: DeclarationSource | None
) -> Mapping[str, Offering]:
    """Each agent's offering over one fleet's admitted declarations."""
    binder = CapabilityBinder(declarations)
    cache: dict[str, bool] = {}

    def provided(requirement: str) -> bool:
        if requirement not in cache:
            cache[requirement] = bool(binder.providers(capability_id(requirement)))
        return cache[requirement]

    result: dict[str, Offering] = {}
    for spec in specs:
        missing = tuple(r for r in spec.requires if not provided(r))
        result[spec.agent_id] = Offering(spec.agent_id, not missing, missing)
    return result
