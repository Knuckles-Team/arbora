"""Whose system a connected server works at (ARBORA-FLEET-R101.58).

A read sends words away too. At a system of the installation they stay where the data of the
person is already. At any other place a stranger reads them. A key alone says nothing about
that: a search of public data has one too. The mark comes from what the connector declares,
and an administrator can set another one. What nobody knows counts as a strange system.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any
from urllib.parse import urlsplit

from arbora.core.capability_binding import declared_value
from arbora.fleet.server_registry import ServerRegistration, registry_view

__all__ = ["System", "Whose", "own_hosts", "whose_system"]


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
#: A setting with such a name says which system it is.
_PLACE = re.compile(r"_(?:URL|URI|HOST|INSTANCE|WORKSPACE|TENANT_ID)(?:_REF)?$")
#: A setting with such a name holds an account, which can be one at any provider.
_ACCOUNT = re.compile(r"_(?:CLIENT_ID|TOKEN|KEY|SECRET|PASSWORD)(?:_REF)?$")
_NOBODY_SAYS = "nothing says whose system it is"
_AT_A_PROVIDER = "it needs an account at a provider"


def _rows(value: Any) -> Iterable[Mapping[str, Any]]:
    """The entries of a list that another party wrote."""
    items = value if isinstance(value, list) else []
    return (item for item in items if isinstance(item, Mapping))


def _needed(declarations: Any, server: str) -> list[str]:
    """The settings without which the connector does not work."""
    profile = declared_value(declarations, server, "profile")
    settings = profile.get("settings") if isinstance(profile, Mapping) else None
    return [
        str(row.get("name", ""))
        for row in _rows(settings)
        if row.get("required") is True
    ]


def _needed_places(declarations: Any, server: str) -> list[str]:
    """Those that name a system. One with a default may well be at a stranger's."""
    return [name for name in _needed(declarations, server) if _PLACE.search(name)]


def _derived(found: ServerRegistration, declarations: Any) -> Whose:
    """What the accepted declaration of the connector says, with what arbora gives it."""
    claims = _rows(declared_value(declarations, found.name, "capabilities"))
    opens = sorted(_OPEN_WEB & {str(claim.get("id")) for claim in claims})
    if opens:
        return Whose(System.OUTSIDE, f"it declares {opens[0]}, so it asks the open web")
    places = _needed_places(declarations, found.name)
    if places:
        return Whose(System.OWN, f"it works only with an own {places[0]}")
    accounts = any(map(_ACCOUNT.search, _needed(declarations, found.name)))
    return Whose(System.UNKNOWN, _AT_A_PROVIDER if accounts else _NOBODY_SAYS)


def _host_in(address: str) -> str:
    """The host of an address, or empty for a reference and for anything else."""
    try:
        return urlsplit(address).hostname or ""
    except ValueError:
        return ""


def own_hosts() -> frozenset[str]:
    """The hosts of the own systems, as far as arbora itself gives their addresses."""
    view = registry_view()
    if view is None:
        return frozenset()
    given = (
        _host_in(found.env.get(name, ""))
        for found in view.snapshot()
        if whose_system(found.name).own
        for name in _needed_places(view.declarations, found.name)
    )
    return frozenset(given) - {""}


def whose_system(server: str) -> Whose:
    """The mark of ``server`` as it is now; the one function that every rule asks."""
    view = registry_view()
    found = view.get(server) if view is not None else None
    if view is None or found is None:
        return Whose(System.UNKNOWN, _NOBODY_SAYS)
    if found.system:
        return Whose(System(found.system), "an administrator set it", True)
    return _derived(found, view.declarations)
