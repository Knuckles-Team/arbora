"""Lock a person out from the host, and let them in again (ARBORA-IDENTITY-R054).

The commands need neither the web interface nor the identity provider, so they also work
when an administrator can not sign in.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from arbora.security.token_age import PROVIDER_SESSION_STAYS

from .cli import BOOTSTRAP_PRINCIPAL, CommandRefused, Environment
from .disabling import DIRECTORY_TOO

__all__ = ["disable", "enable", "end_sessions"]

_PAGE = 1000


async def _page(env: Environment, after: str | None) -> list[dict[str, Any]]:
    request = {"after": after, "limit": _PAGE}
    return list(await env.identity("user", "list", request, "users") or ())


async def _person(env: Environment, named: str) -> str:
    """The directory id of ``named``: an id, or a user name that only one person has.

    User names come from the provider and are no key: two people can have the same one.
    """
    found: dict[str, None] = {}
    after, rows = "", await _page(env, None)
    while rows and rows[-1]["principal_id"] != after:
        if any(row["principal_id"] == named for row in rows):
            return named
        found |= {r["principal_id"]: None for r in rows if r.get("username") == named}
        after = rows[-1]["principal_id"]
        rows = await _page(env, after)
    if not found:
        raise CommandRefused("PERSON_UNKNOWN", f"nobody is named {named}")
    if len(found) > 1:
        ids = ", ".join(found)
        raise CommandRefused(
            "PERSON_AMBIGUOUS", f"more than one person has this name; give an id: {ids}"
        )
    return next(iter(found))


async def disable(env: Environment, named: str) -> dict[str, Any]:
    """Refuse the person from the next request on, and end their sessions."""
    person = await _person(env, named)
    if person == BOOTSTRAP_PRINCIPAL:
        raise CommandRefused(
            "EMERGENCY_ACCOUNT", "the emergency administrator can not be locked out"
        )
    status = {"principal_id": person, "status": "disabled"}
    await env.identity("user", "set_status", status, "done")
    await env.identity("session", "revoke_all", {"id": person}, "done")
    return {"person": person, "status": "disabled"}


async def end_sessions(env: Environment, named: str) -> dict[str, Any]:
    """End every sign-in and the running agents of a person, who may sign in again."""
    person = await _person(env, named)
    await env.identity("session", "revoke_all", {"id": person}, "done")
    return {"person": person, "sessions": "ended", "note": PROVIDER_SESSION_STAYS}


def _now_active(person: str, done: Mapping[str, Any] | None) -> dict[str, Any]:
    """The answer; the port says so when the person stays out all the same."""
    return {"person": person, "status": "active", **(done or {})}


async def enable(
    env: Environment, named: str, directory_too: bool = False
) -> dict[str, Any]:
    """Let the person sign in again, with the rights that their provider states then.

    ``directory_too`` also ends the word of a directory that is gone.
    """
    person = await _person(env, named)
    status = {
        "principal_id": person,
        "status": "active",
        DIRECTORY_TOO: directory_too,
    }
    done = await env.identity("user", "set_status", status, "done")
    return _now_active(person, done)
