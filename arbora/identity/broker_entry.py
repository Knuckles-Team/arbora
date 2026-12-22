"""The identity broker's own entry in the engine's directory (ARBORA-IDENTITY-R013.8).

The engine reads a session back only for a principal its directory holds. Without this
entry a sign-in ends after the right password: the session exists and nobody may read it.
``claim`` creates the entry and ``register-broker`` adds it to a store claimed before. The
entry belongs to the configured broker alone and holds one right, to authenticate.
"""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from arbora.identity.cli import CommandRefused, Environment

__all__ = [
    "BROKER_ROLE",
    "REGISTER_COMMAND",
    "ensure_broker",
    "entry_fault",
    "report_missing_entry",
]

logger = logging.getLogger(__name__)

BROKER_ROLE = "identity-broker"
BROKER_SCOPES = ("identity:authenticate",)
#: What an operator runs when the entry is missing.
REGISTER_COMMAND = "arbora-identity register-broker"
_NOT_FOUND = "IDENTITY_NOT_FOUND"


def _signs_in_itself(view: Mapping[str, Any]) -> bool:
    """Whether somebody could sign in as this account; nobody does that as the broker."""
    proofs = ("has_password", "totp_enrolled", "recovery_codes_left", "is_bootstrap")
    return any(view.get(proof) for proof in proofs) or view.get("source") != "local"


def entry_fault(view: Mapping[str, Any], broker: str) -> str | None:
    """Why ``view`` is not the broker's entry, or ``None``."""
    faults = {
        "another account holds the broker's name": view.get("principal_id") != broker
        or view.get("kind") != "service",
        "the broker's entry is not active": view.get("status") != "active",
        "the broker's entry holds other roles": set(view.get("roles") or ())
        != {BROKER_ROLE},
        "somebody can sign in with the broker's entry": _signs_in_itself(view),
    }
    return next((fault for fault, found in faults.items() if found), None)


async def _role_exists(env: Environment) -> bool:
    """Whether the role is there; one with other rights refuses and stays as it is."""
    roles = await env.identity("access", "list_roles", None, "roles")
    held = next((r for r in roles or () if r.get("role_id") == BROKER_ROLE), None)
    if held is None:
        return False
    if set(held.get("scopes") or ()) != set(BROKER_SCOPES) or held.get("graph_grants"):
        raise CommandRefused("BROKER_ROLE_DIFFERS", f"role {BROKER_ROLE}")
    return True


async def _in_a_group(env: Environment, broker: str) -> bool:
    groups = await env.identity("access", "list_groups", None, "groups")
    return any(broker in (group.get("members") or ()) for group in groups or ())


def _username(broker: str) -> str:
    """A name the directory accepts for every id; the id may hold characters a name may not."""
    return f"{BROKER_ROLE}-{hashlib.sha256(broker.encode()).hexdigest()[:12]}"


async def _present(env: Environment, broker: str) -> dict[str, Any] | None:
    try:
        return dict(await env.identity("user", "get", {"id": broker}, "user"))
    except Exception as error:
        if getattr(error, "code", "") == _NOT_FOUND:
            return None
        raise


async def _create(env: Environment, broker: str) -> None:
    entry = {"kind": "service", "principal_id": broker, "username": _username(broker)}
    try:
        await env.identity(
            "user", "create", {**entry, "roles": [BROKER_ROLE]}, "principal"
        )
    except Exception as error:
        if getattr(error, "code", "") == "IDENTITY_COLLISION":
            raise CommandRefused(
                "BROKER_NAME_TAKEN", "another account holds the broker's name"
            ) from None
        raise


async def ensure_broker(env: Environment, broker: str) -> bool:
    """Create the entry of ``broker`` when it is missing; ``True`` when it was.

    The role comes first, so a run that stops in between is completed by the next one.
    An entry that exists is only checked: this function changes no rights of anybody.
    """
    role = await _role_exists(env)
    present = await _present(env, broker)
    if present is not None:
        fault = entry_fault(present, broker)
        if fault is None and not role:
            fault = "the broker's role is missing"
        if fault is None and await _in_a_group(env, broker):
            fault = "the broker's entry belongs to a group"
        if fault is not None:
            raise CommandRefused("BROKER_NAME_TAKEN", fault)
        return False
    if not role:
        request = {"role_id": BROKER_ROLE, "name": BROKER_ROLE, "graph_grants": []}
        await env.identity(
            "access", "upsert_role", {**request, "scopes": list(BROKER_SCOPES)}, "done"
        )
    await _create(env, broker)
    return True


async def _fault_at_start(read: Callable[[str], Awaitable[Any]], broker: str) -> str:
    """Why nobody can sign in with a local account, or an empty text."""
    try:
        return entry_fault(await read(broker), broker) or ""
    except Exception as error:
        code = str(getattr(error, "code", ""))
        logger.debug("the broker's entry was not read", exc_info=True)
        if code == _NOT_FOUND:
            return "the identity broker has no entry in the engine's directory"
        if code == "IDENTITY_NOT_INITIALIZED":  # the sign-in page and ``claim`` say so
            return ""
        return f"the identity broker's entry could not be read ({code or type(error).__name__})"


async def report_missing_entry(
    read: Callable[[str], Awaitable[Any]], broker: str
) -> None:
    """Say at the start that sign-in will fail and what repairs it.

    Arbora starts all the same: the repair is a command beside the running service.
    """
    if fault := await _fault_at_start(read, broker):
        logger.warning(
            "Nobody can sign in with a local account: %s. Run on this host: %s",
            fault,
            REGISTER_COMMAND,
        )
