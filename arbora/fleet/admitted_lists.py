"""The tools that an administrator confirmed for everybody (ARBORA-IDENTITY-R059.8).

A server that answers each person differently has no list for all. An administrator who
looks at its tools and confirms them makes one: the definitions they saw stand in the
registration of the server, beside their digests, and the catalog reads them from there
like the list of any other server without a pack. What the server tells one person beyond
them stays with that person (ARBORA-FLEET-R021.5).
"""

from __future__ import annotations

import json
from collections.abc import Collection, Mapping
from dataclasses import replace
from types import MappingProxyType
from typing import Any

from arbora.fleet.catalog_items import CatalogItem
from arbora.fleet.child_payload_bounds import _child_tool_admitted
from arbora.fleet.oauth_brokers import (
    answers_per_person,
    oauth_gated,
)
from arbora.fleet.server_registry import (
    RegistryRefused,
    ServerRegistration,
    registry_view,
)

__all__ = [
    "admitted_lists",
    "confirmed_definitions",
    "has_no_list_for_all",
    "serves_tool",
    "with_admitted_lists",
    "with_the_entry",
]

#: The most that the confirmed definitions of one server can hold in its record.
_LARGEST = 512 * 1024
_TOO_LARGE = "the definitions of these tools are too long; confirm fewer of them"
_NOTHING: Mapping[str, Any] = MappingProxyType({})


def has_no_list_for_all(registration: ServerRegistration | None) -> bool:
    """Whether a server without a pack tells its tools only to the person who asks."""
    if registration is None or registration.has_pack:
        return False
    return answers_per_person(registration.child_config())


def confirmed_definitions(
    info: Mapping[str, Any], tools: Collection[str]
) -> tuple[dict[str, Any], ...]:
    """The definitions of these tools, as the server gave them to the administrator.

    Raises:
        RegistryRefused: they are more than one record holds.
    """
    rows = [row for row in info.get("tools") or () if row.get("name") in tools]
    text = json.dumps(rows)
    if len(text) > _LARGEST:
        raise RegistryRefused("REGISTRATION_INVALID", _TOO_LARGE)
    return tuple(json.loads(text))


def admitted_lists() -> dict[str, dict[str, Any]]:
    """What the catalog shows of each server that has no list for all, once confirmed."""
    view = registry_view()
    return {
        found.name: {"error": None, "tools": found.definitions}
        for found in (() if view is None else view.snapshot())
        if found.definitions and found.wanted and has_no_list_for_all(found)
    }


def with_admitted_lists(
    held: Mapping[str, Mapping[str, Any]],
) -> dict[str, Mapping[str, Any]]:
    """The answers of the servers, each with the list that was confirmed for everybody."""
    lists = admitted_lists()
    return {**held, **{name: {**held.get(name, {}), **lists[name]} for name in lists}}


def with_the_entry(merged: dict[str, CatalogItem]) -> None:
    """Apply what the deployment says of each server to the items that are served.

    A tool that it switched off is served on no way, and an item of a server that asks
    for a person's own account says so.
    """
    servers = {item.server for item in merged.values() if item.server}
    configs = {name: _config(name) for name in servers}
    for item_id, item in tuple(merged.items()):
        config = configs.get(item.server or "", _NOTHING)
        if item.kind == "tool" and not serves_tool(config, item.name):
            del merged[item_id]
        elif oauth_gated(config):
            account = f"needs your own sign-in to {item.server}"
            details = {**(item.details or {}), "account": account}
            merged[item_id] = replace(item, details=details)


def _config(server: str) -> Mapping[str, Any]:
    view = registry_view()
    found = view.get(server) if view is not None else None
    return _NOTHING if found is None else found.child_config()


def serves_tool(config: Mapping[str, Any], tool: str) -> bool:
    """Whether the deployment lets this server serve the tool (ARBORA-FLEET-R101.60)."""
    allowed, denied = config.get("enabledTools"), config.get("disabledTools")
    return _child_tool_admitted(tool, allowed, denied)
