"""What ``fleet.servers`` reports about a registered server's class (ARBORA-FLEET-R101.9).

A pending entry carries the reason it is not callable and the exact operation
call that admits it. An admitted external entry reports the definitions held
for re-approval. A connector entry reports its class only.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping
from functools import partial
from typing import Any

from arbora.fleet.admission import admission
from arbora.fleet.admitted_lists import serves_tool
from arbora.fleet.catalog_sources import external_definitions
from arbora.fleet.launch_gate import launch_detail
from arbora.fleet.release_proof import (
    asks_no_more,
    awaits_confirmation,
    changed_tools,
    confirmed_effects,
    declared_effects,
    known_facts,
    stated_effects,
)
from arbora.fleet.server_admin import (
    admit_call,
    definitions_digest,
    endpoint_notice,
)
from arbora.fleet.server_class import held_items, stdio_notice
from arbora.fleet.server_registry import registry_view
from arbora.fleet.whose_system import whose_system

__all__ = ["class_row", "no_probe", "registered_names", "what_to_confirm"]

_ALONE = "the server tells its tools only to a person with an account there"
_HOW_TO_CONFIRM = (
    "connect the account, then call fleet.catalog.refresh for {}: its answer has the "
    "call that confirms the tools"
)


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
    return frozenset(r.name for r in rows if r.wanted)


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
        **_admission_detail(name),
        "system": whose_system(name).shown(),
        **stdio_notice(registration),
        **launch_detail(registration),
        **endpoint_notice(registration),
    }


def _admission_detail(name: str) -> dict[str, Any]:
    """Why nobody can use the server now and what ends that; empty when it can be used."""
    found = admission(known_facts(name))
    shown = {
        "state": found.state.value,
        "reason": found.why,
        "next_step": found.next_step,
    }
    return {} if found.admitted else {"admission": shown}


def _all_confirmed(
    name: str, stated: dict[str, str], definitions: Callable[[], dict[str, str]]
) -> bool:
    covered = all(asks_no_more(name, tool, effect) for tool, effect in stated.items())
    return covered and not changed_tools(name, definitions)


def _confirm_detail(
    registration: Any, definitions: Callable[[], dict[str, str]]
) -> dict[str, Any]:
    """The call that confirms the tools of a connector without a proven pack (R101.40)."""
    return _confirmation_call(
        registration.name, stated_effects(registration.name), definitions
    )


def _confirmation_call(
    name: str, stated: dict[str, str], definitions: Callable[[], dict[str, str]]
) -> dict[str, Any]:
    if not stated or not awaits_confirmation(name):
        return {}
    if _all_confirmed(name, stated, definitions):
        return {}
    digests = definitions()
    return {
        "reason": "every tool that was not confirmed asks a person for each call",
        "admit": admit_call(name, definitions_digest(digests), effects=stated),
    }


def what_to_confirm(name: str, info: Mapping[str, Any]) -> dict[str, Any]:
    """What a person can confirm of the answer that the server gave to them alone.

    The status shows no list of such a server, so the call that confirms its tools goes
    to the person who asked for them (ARBORA-IDENTITY-R059.8).
    """
    view = registry_view()
    found = view.get(name) if view is not None else None
    if found is None or info.get("error"):
        return {}
    definitions = partial(_taken_digests, name, info)
    if found.kind == "external" and not found.approved_by:
        digest = definitions_digest(definitions())
        effects = dict.fromkeys(_served_effects(found, info), "write")
        return {"admit": admit_call(name, digest, effects=effects)}
    if found.kind == "external":
        return _external_detail(found, definitions)
    return _confirmation_call(name, _served_effects(found, info), definitions)


def _served_effects(registration: Any, info: Mapping[str, Any]) -> dict[str, str]:
    """What each tool says of itself, without those that the deployment switched off."""
    served = partial(serves_tool, registration.child_config())
    return {t: effect for t, effect in declared_effects(info).items() if served(t)}


def _shown_to_each_alone(registration: Any) -> dict[str, Any]:
    """Where the tools of a server stand that tells them only to a person."""
    from arbora.fleet.oauth_brokers import oauth_gated

    name = registration.name
    gated = oauth_gated(registration.child_config())
    if not gated or confirmed_effects(name) or not awaits_confirmation(name):
        return {}
    return {"reason": _ALONE, "next_step": _HOW_TO_CONFIRM.format(name)}


def _connector_detail(
    registration: Any, definitions: Callable[[], dict[str, str]]
) -> dict[str, Any]:
    """What is open for a connector: its confirmation, its credential and its hold.

    The digests of the definitions are computed for a connector that a person has to
    confirm, and for no other: with a hundred connectors that was a large part of every
    ``fleet.servers`` call.
    """
    return (
        _confirm_detail(registration, definitions)
        | _shown_to_each_alone(registration)
        | _credential_detail(registration)
        | _hold_detail(registration)
    )


def _credential_detail(registration: Any) -> dict[str, Any]:
    """Why a connector gets no service credential (ARBORA-FLEET-R101.21)."""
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


def _hold_detail(registration: Any) -> dict[str, Any]:
    """Why a connector may not judge its calls, and the operation that releases the hold."""
    if not registration.by_call_hold:
        return {}
    return {
        "effect_hold": registration.by_call_hold,
        "effect_hold_hint": "each statement and raw request of this connector needs a plan "
        "until a person calls fleet.server.release_hold in the console",
    }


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
    """The definitions an admitted server holds for re-approval, with the call that approves them.

    A server of the fleet file that nobody has admitted yet shows the first such call.
    """
    digests = definitions()
    held = held_items(registration.approved, digests) if digests else ()
    return {"held": list(held), **_to_approve(registration, digests, held)}


def _to_approve(
    registration: Any, digests: Mapping[str, str], held: Collection[str]
) -> dict[str, Any]:
    """The call that a person still has to make for an external server, or nothing."""
    call = {"admit": admit_call(registration.name, definitions_digest(digests))}
    if held:
        return {"state": "held", **call}
    return call if digests and not registration.approved_by else {}
