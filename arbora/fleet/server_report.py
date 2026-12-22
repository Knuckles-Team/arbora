"""What ``fleet.servers`` reports about a registered server's class (ARBORA-FLEET-R101.9).

A pending entry carries the reason it is not callable and the exact operation
call that admits it. An admitted external entry reports the definitions held
for re-approval. A connector entry reports its class only.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from arbora.fleet.catalog_sources import external_definitions
from arbora.fleet.connector_takeover import takeover_state
from arbora.fleet.server_admin import admit_call, definitions_digest
from arbora.fleet.server_class import held_items, stdio_notice
from arbora.fleet.server_registry import registry_view
from arbora.fleet.takeover_service import RELEASE_GUIDANCE, REPLACE_GUIDANCE

__all__ = ["class_row", "no_probe", "refusal_row", "registered_names"]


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
    digests = _digests(name, probe)
    describe = {
        "connector": _connector_detail,
        "pending": _held_back_detail,
        "external": _external_detail,
    }[registration.kind]
    return {
        **row,
        **describe(registration, digests),
        **_refused_detail(registration),
        **stdio_notice(registration),
    }


def _held_back_detail(registration: Any, digests: Any) -> dict[str, Any]:
    """A connector whose takeover ended is not a new server that waits for a class."""
    unproven = registration.takeover is not None and not registration.proven
    describe = _connector_detail if unproven else _pending_detail
    return describe(registration, digests)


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


def refusal_row(code: str | None) -> dict[str, str]:
    """Why a connector is refused, and what an operator does about it."""
    if not code:
        return {}
    guidance = RELEASE_GUIDANCE.get(code)
    return {"reason": f"{code}: {guidance}" if guidance else code}


def _connector_detail(registration: Any, _digests: dict[str, str]) -> dict[str, Any]:
    """The state of a connector without a release record: served for a time, or ended."""
    if registration.takeover is None or registration.proven:
        return {}
    state = takeover_state(registration)
    return {
        "state": {"active": "taken_over"}.get(state, state),
        "until": registration.takeover.until,
        "reason": REPLACE_GUIDANCE,
    }


def _pending_detail(registration: Any, digests: dict[str, str]) -> dict[str, Any]:
    """Why a pending server is not callable, and the exact call that admits it."""
    digest = definitions_digest(digests) if digests else "<probe first>"
    return {
        "state": "pending",
        "reason": "not admitted: not callable until an operator admits it",
        "admit": admit_call(registration.name, digest),
    }


def _external_detail(registration: Any, digests: dict[str, str]) -> dict[str, Any]:
    """The definitions an admitted server holds for re-approval, with the call that approves them."""
    held = held_items(registration.approved, digests) if digests else ()
    detail: dict[str, Any] = {"held": list(held)}
    if held:
        detail.update(
            state="held",
            admit=admit_call(registration.name, definitions_digest(digests)),
        )
    return detail
