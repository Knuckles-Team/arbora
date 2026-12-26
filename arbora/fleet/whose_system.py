"""Whose system a connected server works at (ARBORA-FLEET-R101.58).

A read sends words away too. At the system of the installation, or at a provider where the
installation has its account, they stay where the data of the person is already. At any other
place a stranger reads them. The mark comes from what the connector declares, and an
administrator can set another one. What nobody knows counts as a strange system.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from arbora.core.capability_binding import declared_value
from arbora.fleet.server_registry import ServerRegistration, registry_view

__all__ = ["System", "Whose", "whose_system"]


class System(StrEnum):
    """Who has the system behind a server."""

    OWN = "own"
    OUTSIDE = "outside"
    #: Nothing says it; every rule treats it as an outside system.
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class Whose:
    """The mark of one server, and the reason in words for a person."""

    system: System
    why: str
    #: Whether an administrator decided it.
    set_by_a_person: bool = False

    @property
    def own(self) -> bool:
        return self.system is System.OWN

    def shown(self) -> dict[str, Any]:
        """The mark as a list of servers and an answer name it."""
        mark = {"mark": self.system.value, "why": self.why}
        return {**mark, "set_by_a_person": self.set_by_a_person}


#: What a connector declares when it searches or opens what anybody can publish.
_OPEN_WEB = frozenset({"papers", "search", "web", "web.extract", "web.search"})
#: A setting with such a name holds the address of a system or an account there.
_PLACE = re.compile(
    r"_(?:URL|URI|HOST|INSTANCE|WORKSPACE|TENANT_ID|CLIENT_ID|TOKEN|KEY|SECRET|PASSWORD)"
    r"(?:_REF)?$"
)
_NOBODY_SAYS = "nothing says whose system it is"


def _rows(value: Any) -> Iterable[Mapping[str, Any]]:
    """The entries of a list that another party wrote."""
    items = value if isinstance(value, list) else []
    return (item for item in items if isinstance(item, Mapping))


def _places(declarations: Any, server: str) -> dict[str, bool]:
    """The settings that name a system or an account, and whether each is required."""
    profile = declared_value(declarations, server, "profile")
    settings = profile.get("settings") if isinstance(profile, Mapping) else None
    return {
        str(row["name"]): row.get("required") is True
        for row in _rows(settings)
        if _PLACE.search(str(row.get("name", "")))
    }


def _derived(found: ServerRegistration, declarations: Any) -> Whose:
    """What the accepted declaration of the connector says, with what arbora gives it."""
    claims = _rows(declared_value(declarations, found.name, "capabilities"))
    opens = sorted(_OPEN_WEB & {str(claim.get("id")) for claim in claims})
    if opens:
        return Whose(System.OUTSIDE, f"it declares {opens[0]}, so it asks the open web")
    places = _places(declarations, found.name)
    needed = [name for name, required in places.items() if required]
    if needed:
        return Whose(System.OWN, f"it works only with an own {needed[0]}")
    given = [name for name in places if found.env.get(name)]
    if given:
        return Whose(System.OWN, f"this installation gives it {given[0]}")
    return Whose(System.UNKNOWN, _NOBODY_SAYS)


def whose_system(server: str) -> Whose:
    """The mark of ``server`` as it is now; the one function that every rule asks."""
    view = registry_view()
    found = view.get(server) if view is not None else None
    if view is None or found is None:
        return Whose(System.UNKNOWN, _NOBODY_SAYS)
    if found.system:
        return Whose(System(found.system), "an administrator set it", True)
    return _derived(found, view.declarations)
