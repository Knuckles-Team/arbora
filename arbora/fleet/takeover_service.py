"""Take over connectors without a release record, once, and end it (ARBORA-FLEET-R101.19).

The decision is one create-only record of the first start after an upgrade. It names
each connector that the manifest lists, that the engine already held a pack of and that
is inside the deployment's own network. No operation and no later start adds a name.

The release gate asks here when a connector has no release record. A record that is
wrong is refused as before, and a connector that proved its release once never falls
back.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from types import MappingProxyType
from typing import Any

from scion_sdk.runner.errors import ReleaseVerificationError

from arbora.fleet.connector_takeover import (
    TAKEOVER_SECONDS,
    WARNING_SECONDS,
    Takeover,
    in_private_network,
    takeover_endpoint,
    takeover_state,
)
from arbora.fleet.server_registry import (
    RegistryRefused,
    ServerRegistration,
    ServerRegistry,
    ServerRegistryView,
    end_takeover,
    registry_view,
)

__all__ = [
    "RELEASE_GUIDANCE",
    "REPLACE_GUIDANCE",
    "decide_takeovers",
    "note_proof",
    "report_takeovers",
    "takeover_rows",
    "taken_over_names",
    "tolerate",
]

logger = logging.getLogger("arbora.fleet.takeover")

_TOPIC = "takeover-decision"
#: The refusals that say "no release record exists"; every other one stays a refusal.
NO_RECORD = frozenset({"RELEASE_DIGEST_UNREPORTED", "RELEASE_SOURCE_UNKNOWN"})

#: What an operator has to do about a connector whose takeover ended.
REPLACE_GUIDANCE = "replace by a version with a release record"
#: What an operator has to do about a refused release, by code.
RELEASE_GUIDANCE: Mapping[str, str] = MappingProxyType(
    {
        "RELEASE_DIGEST_UNREPORTED": (
            "the connector is built with scion-sdk older than 0.12.0, which has no "
            "release record; replace it by a version built with a current scion-sdk"
        ),
        "RELEASE_SOURCE_UNKNOWN": (
            "the published package names no source commit; replace it by a version "
            "released with a current scion-sdk"
        ),
    }
)


# -- the one decision ----------------------------------------------------


def _eligible(registration: ServerRegistration) -> bool:
    """A connector of the manifest, written by the seed, at an address of our own network."""
    from_manifest = registration.kind == "connector" and registration.origin == "seed"
    return bool(
        from_manifest
        and registration.package
        and not registration.proven
        and registration.url
        and in_private_network(registration.url)
    )


def decide_takeovers(
    registry: ServerRegistry,
    view: ServerRegistryView,
    packs_held: Callable[[tuple[str, ...]], frozenset[str]],
    *,
    now: float | None = None,
) -> None:
    """Record once which connectors are taken over, then mark their registrations.

    With a fault in the fleet file or the manifest, or with an empty registry, the
    names are not known yet: nothing is decided, and the next bind tries again.
    """
    if not view.snapshot() or (view.faults and registry.decision(_TOPIC) is None):
        return

    def decide() -> dict[str, Any]:
        named = {r.name: takeover_endpoint(r) for r in view.snapshot() if _eligible(r)}
        held = packs_held(tuple(sorted(named))) if named else frozenset()
        start = time.time() if now is None else now
        return {
            "until": start + TAKEOVER_SECONDS,
            "servers": {name: named[name] for name in sorted(held & set(named))},
        }

    decision = registry.decide_once(_TOPIC, decide, "seed")
    for name, endpoint in decision["servers"].items():
        _mark(registry, view, name, endpoint, float(decision["until"]))


def _mark(
    registry: ServerRegistry,
    view: ServerRegistryView,
    name: str,
    endpoint: str,
    until: float,
) -> None:
    """Mark one decided connector; a changed, proven or once marked record stays."""
    current = view.get(name)
    if current is None or current.takeover is not None or not _eligible(current):
        return
    if takeover_endpoint(current) != endpoint:
        return
    mark = Takeover(endpoint=endpoint, until=until)
    registry.amend(
        name,
        lambda found: found.model_copy(update={"takeover": mark}),
        action="take_over",
        actor="seed",
    )


# -- the release gate ----------------------------------------------------


def _registered(name: str) -> ServerRegistration | None:
    view = registry_view()
    return view.get(name) if view is not None and view.loaded else None


async def _amend(
    name: str, change: Callable[[ServerRegistration], ServerRegistration], action: str
) -> bool:
    """Write one change of the record; ``False`` when it could not be written."""
    from arbora.fleet.server_admin import server_admin

    admin = server_admin()
    if admin is None:
        return False
    for _attempt in range(3):
        try:
            await admin.amend(name, change, action)
            return True
        except RegistryRefused as refused:
            if refused.code != "REGISTRATION_CONFLICT":
                break
    logger.error("the record of %s was not changed (%s)", name, action)
    return False


async def note_proof(name: str) -> None:
    """Record that ``name`` passed the release gate; from then on nothing less is enough.

    A taken-over connector is refused while this cannot be written, so that a later
    start can not take it for unproven.
    """
    registration = _registered(name)
    if registration is None or registration.proven:
        return
    written = await _amend(
        name, lambda found: found.model_copy(update={"proven": True}), "prove"
    )
    if not written and registration.takeover is not None:
        raise ReleaseVerificationError("RELEASE_PIN_UNAVAILABLE")


def _identity(session: Any) -> str:
    """The name and version a server gave in its ``initialize`` result."""
    info = getattr(session, "server_info", None)
    return f"{getattr(info, 'name', '')} {getattr(info, 'version', '')}".strip()


async def tolerate(
    session: Any, name: str, refusal: ReleaseVerificationError
) -> Mapping[str, Any]:
    """Admit a taken-over connector that has no release record, or raise ``refusal``."""
    from arbora.fleet.release_gate import refusal_reason

    registration = _registered(name)
    state = takeover_state(registration)
    if refusal_reason(refusal) not in NO_RECORD or state != "active":
        raise refusal
    assert registration is not None and registration.takeover is not None
    await _same_server(session, registration, refusal)
    return {
        "state": "taken_over",
        "verified": False,
        "until": registration.takeover.until,
    }


async def _same_server(
    session: Any, registration: ServerRegistration, refusal: ReleaseVerificationError
) -> None:
    """Bind the takeover to the first server identity it sees; another one ends it."""
    takeover, identity = registration.takeover, _identity(session)
    assert takeover is not None
    if takeover.served == identity:
        return
    if takeover.served:
        await _amend(
            registration.name,
            lambda found: end_takeover(found, "SERVER_CHANGED"),
            "end_takeover",
        )
        raise refusal
    bound = takeover.model_copy(update={"served": identity})
    if not await _amend(
        registration.name,
        lambda found: found.model_copy(update={"takeover": bound}),
        "bind_takeover",
    ):
        raise refusal


async def prove_now(registration: ServerRegistration, config: Any) -> None:
    """The one release check a person starts for a connector whose takeover is over.

    It is the only connection that carries the credential after the end. The server
    needs it before it answers ``initialize``.
    """
    from fastmcp import Client

    from arbora.fleet.client_toolsets import connector_transport
    from arbora.fleet.onboarding_capture import _child_auth
    from arbora.fleet.release_gate import admit_release, refusal_reason

    transport = connector_transport(registration.url, pinned=True)
    try:
        # release-gate: covered by arbora.fleet.takeover_service.prove_now
        async with Client(transport, auth=_child_auth(config), timeout=60) as client:
            await admit_release(client, registration.name)
    except ReleaseVerificationError as refusal:
        code = refusal_reason(refusal)
        raise RegistryRefused("RELEASE_NOT_PROVEN", code) from refusal
    except Exception as exc:
        raise RegistryRefused("SERVER_UNREACHABLE", type(exc).__name__) from exc


# -- what an operator sees -----------------------------------------------


def _marked() -> tuple[ServerRegistration, ...]:
    view = registry_view()
    rows = view.snapshot() if view is not None and view.loaded else ()
    return tuple(r for r in rows if r.takeover is not None and not r.proven)


def taken_over_names() -> frozenset[str]:
    """The connectors that are served without a release record now."""
    return frozenset(r.name for r in _marked() if takeover_state(r) == "active")


def _date(seconds: float) -> str:
    return datetime.fromtimestamp(seconds, UTC).isoformat(timespec="minutes")


def takeover_rows(now: float | None = None) -> list[dict[str, Any]]:
    """Each taken-over connector with its state, its end and whether that end is near."""
    current = time.time() if now is None else now
    rows: list[dict[str, Any]] = []
    for registration in _marked():
        takeover = registration.takeover
        assert takeover is not None
        state = takeover_state(registration, current)
        row: dict[str, Any] = {
            "server": registration.name,
            "state": state,
            "until": _date(takeover.until),
            "ends_soon": state == "active"
            and takeover.until - current <= WARNING_SECONDS,
            "prolonged": takeover.prolonged,
        }
        if state != "active":
            row["reason"] = takeover.ended or REPLACE_GUIDANCE
        rows.append(row)
    return rows


def report_takeovers() -> None:
    """Publish the taken-over connectors and write one line about them."""
    from arbora.observability.gateway_metrics import publish_fleet_takeovers

    active = {
        r.name: r.takeover.until
        for r in _marked()
        if r.takeover is not None and takeover_state(r) == "active"
    }
    publish_fleet_takeovers(active)
    if not active:
        return
    soon = min(active.values()) - time.time() <= WARNING_SECONDS
    logger.log(
        logging.WARNING if soon else logging.INFO,
        "%d connectors are served without a release record: %s",
        len(active),
        ", ".join(f"{name} until {_date(active[name])}" for name in sorted(active)),
    )
