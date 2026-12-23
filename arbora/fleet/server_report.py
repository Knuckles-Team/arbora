"""What ``fleet.servers`` reports about a registered server's class (ARBORA-FLEET-R101.9).

A pending entry carries the reason it is not callable and the exact operation
call that admits it. An admitted external entry reports the definitions held
for re-approval. A connector entry reports its class only.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from functools import partial
from typing import Any

from arbora.fleet.catalog_sources import external_definitions
from arbora.fleet.server_admin import admit_call, definitions_digest
from arbora.fleet.server_class import held_items, stdio_notice
from arbora.fleet.server_registry import registry_view

__all__ = ["class_row", "no_probe", "registered_names"]


def no_probe(_server: str) -> None:
    """The probe of a server when the host gives no cached probe."""
    return None


def registered_names() -> list[str]:
    """The names of every registered server, or none while the registry is unread."""
    view = registry_view()
    return [r.name for r in view.snapshot()] if view and view.loaded else []


def serving_names() -> frozenset[str]:
    """The names of the registered servers an operator has enabled."""
    view = registry_view()
    rows = view.snapshot() if view and view.loaded else ()
    return frozenset(r.name for r in rows if r.desired == "enabled")


def class_row(name: str, probe: Mapping[str, Any] | None) -> dict[str, Any]:
    """The class fields of one server row; empty for a server the registry lacks."""
    view = registry_view()
    registration = view.get(name) if view and view.loaded else None
    if registration is None:
        return {}
    row: dict[str, Any] = {
        "class": registration.kind,
        "state": registration.desired,
        "auth": registration.auth.kind,
    }
    describe = {
        "connector": _connector_detail,
        "pending": _pending_detail,
        "external": _external_detail,
    }[registration.kind]
    return {
        **row,
        **describe(registration, partial(_digests, name, probe)),
        **_refused_detail(registration),
        **stdio_notice(registration),
    }


def _connector_detail(registration: Any, _digests: Any) -> dict[str, Any]:
    """Why a connector gets no service credential (ARBORA-FLEET-R101.21).

    A connector's row shows no definitions, so nothing computes their digests here: with
    a hundred connectors that was a large part of every ``fleet.servers`` call.
    """
    from arbora.security.service_addresses import SETTING_HINT, named_by_deployment

    if not registration.url or named_by_deployment(registration.url):
        return {}
    return {
        "service_credential": "not_sent",
        "service_credential_hint": SETTING_HINT,
    }


def _refused_detail(registration: Any) -> dict[str, Any]:
    """The seed inputs refused as literal secrets, and how to give them (names only)."""
    if not registration.refused:
        return {}
    return {
        "refused": list(registration.refused),
        "refused_hint": "give each as a reference: env://NAME, vault://PATH or secret://NAME, "
        "through fleet.server.update",
    }


def _taken_digests(name: str, probe: Mapping[str, Any]) -> dict[str, str]:
    """The digests taken from the full probe, or computed from the rows it holds."""
    return dict(probe.get("definition_digests") or external_definitions(name, probe)[1])


def _digests(name: str, probe: Mapping[str, Any] | None) -> dict[str, str]:
    if not probe or probe.get("error"):
        return {}
    return _taken_digests(name, probe)


def _pending_detail(
    registration: Any, definitions: Callable[[], dict[str, str]]
) -> dict[str, Any]:
    """Why a pending server is not callable, and the exact call that admits it."""
    digests = definitions()
    digest = definitions_digest(digests) if digests else "<probe first>"
    return {
        "state": "pending",
        "reason": "not admitted: not callable until an operator admits it",
        "admit": admit_call(registration.name, digest),
    }


def _external_detail(
    registration: Any, definitions: Callable[[], dict[str, str]]
) -> dict[str, Any]:
    """The definitions an admitted server holds for re-approval, with the call that approves them."""
    digests = definitions()
    held = held_items(registration.approved, digests) if digests else ()
    detail: dict[str, Any] = {"held": list(held)}
    if held:
        detail.update(
            state="held",
            admit=admit_call(registration.name, definitions_digest(digests)),
        )
    return detail
