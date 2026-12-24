"""What a person holds at this moment, composed from four reads (ARBORA-IDENTITY-R009.3).

The engine resolves a person only from that person's own live credential and refuses to
resolve one by name, so the host's process reads the parts: the person's record, the roles
that reach them (their own, their groups' and those of the provider's rules), the rights of
each role, and the groups. An answer that is incomplete refuses the person.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from .engine import IdentityUnavailable

__all__ = ["PresentPerson", "present_person"]

#: How the engine marks a role of its identity store in a principal's role list.
_STORE_ROLE = "idm:"


@dataclass(frozen=True, slots=True)
class PresentPerson:
    """A person of the directory with the rights they hold now."""

    principal_id: str
    username: str
    kind: str
    status: str
    is_bootstrap: bool
    mfa_required: bool
    roles: tuple[str, ...]
    groups: tuple[str, ...]
    scopes: tuple[str, ...]
    #: When the engine last applied a sign-in to the person (epoch milliseconds).
    last_sign_in_ms: int = 0


def _last_sign_in(user: Mapping[str, Any]) -> int:
    return int(user.get("last_login_at_ms") or 0)


def _rows(value: Any, key: str) -> dict[str, Mapping[str, Any]]:
    if not isinstance(value, list) or not all(
        isinstance(row, Mapping) for row in value
    ):
        raise IdentityUnavailable("the directory's answer is outside its contract")
    return {str(row[key]): row for row in value if row.get(key)}


def _names(value: Any) -> Iterable[str]:
    if not isinstance(value, list | tuple | set) or not all(
        isinstance(name, str) for name in value
    ):
        raise IdentityUnavailable("the directory's answer is outside its contract")
    return value


def _text(row: Mapping[str, Any], name: str) -> str:
    return str(row.get(name) or "")


def reached_roles(principal: str, status: str, reached: Any) -> set[str]:
    """The roles that count now; none for a person who is not active."""
    if status != "active":
        return set()
    if not isinstance(reached, Mapping) or reached.get("agent_id") != principal:
        raise IdentityUnavailable("the person's roles are not in the answer")
    names = _names(reached.get("roles"))
    stored = {name for name in names if name.startswith(_STORE_ROLE)}
    return {name.removeprefix(_STORE_ROLE) for name in stored}


def _scopes_of(roles: list[Mapping[str, Any]]) -> tuple[str, ...]:
    return tuple(
        sorted({scope for role in roles for scope in _names(role.get("scopes"))})
    )


def present_person(
    principal: str, user: Any, reached: Any, roles: Any, groups: Any
) -> PresentPerson:
    """The person of four engine answers.

    ``reached`` is the engine's list of the roles that count for the principal now. It names
    nobody who is disabled, so an active person without it is an incomplete answer.

    Raises:
        IdentityUnavailable: an answer is missing, names somebody else or is malformed.
    """
    if not isinstance(user, Mapping) or user.get("principal_id") != principal:
        raise IdentityUnavailable("the answer names no person")
    status = _text(user, "status")
    known = _rows(roles, "role_id")
    held = sorted(reached_roles(principal, status, reached) & set(known))
    joined = {
        name: group
        for name, group in _rows(groups, "group_id").items()
        if principal in (group.get("members") or ())
    }
    return PresentPerson(
        principal_id=principal,
        username=_text(user, "username"),
        kind=_text(user, "kind"),
        status=status,
        is_bootstrap=user.get("is_bootstrap") is not False,
        mfa_required=any(
            group.get("mfa_required") is not False for group in joined.values()
        ),
        roles=tuple(held),
        groups=tuple(sorted(joined)),
        scopes=_scopes_of([known[name] for name in held]),
        last_sign_in_ms=_last_sign_in(user),
    )
