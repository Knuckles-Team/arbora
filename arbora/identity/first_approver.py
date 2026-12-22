"""``arbora-identity add-approver``: the first person who may approve (ARBORA-IDENTITY-R013.4).

An approval counts only when the engine's directory names an active person of the approver
group, so a store without one can approve nothing. This command adds that one person. It
runs on the host only, with a credential made for this one run (``arbora.identity_cli``):
no served operation or connector reaches it, and the running process lacks the right. Every further
approver is added by ``identity.groups.set_members``, which the first approver approves.
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Any

from arbora.identity.cli import CommandRefused, Environment

__all__ = ["APPROVER_GROUP", "add_approver"]

APPROVER_GROUP = "action-approvers"
#: The roles of the group and the scopes each one is created with when it is missing.
_ROLES: Mapping[str, tuple[str, ...]] = MappingProxyType(
    {"operator": (), APPROVER_GROUP: ("approvals:read", "approvals:decide")}
)
_PAGE = 100
_MAX_PAGES = 100


async def _links(env: Environment, subject: str) -> dict[str, str]:
    """The person each registered provider links ``subject`` to."""
    found = {}
    for row in await env.identity("idp", "list", None, "idps") or ():
        name = str(row.get("idp_id"))
        link = await env.identity(
            "idp",
            "resolve_link",
            {"idp_id": name, "subject": subject},
            "linked_principal",
        )
        person = (link or {}).get("principal_id")
        found[name] = str(person or "")
    return found


async def _held_link(env: Environment, provider: str, subject: str) -> str:
    """The person ``provider`` links ``subject`` to; another provider's link refuses."""
    links = await _links(env, subject)
    if provider not in links:
        raise CommandRefused("PROVIDER_UNKNOWN", provider)
    if any(who for name, who in links.items() if name != provider):
        raise CommandRefused("SUBJECT_AMBIGUOUS", "another provider links it")
    return links[provider]


async def _person_of(
    env: Environment, provider: str, subject: str, person: str
) -> tuple[str, bool]:
    """``(person, linked already)``; an existing link is never moved."""
    held = await _held_link(env, provider, subject)
    if held and person and held != person:
        raise CommandRefused("LINK_OWNERSHIP_CHANGES", f"linked to {held}")
    if not held and not person:
        raise CommandRefused(
            "SUBJECT_NOT_LINKED", "sign in once, or name the person with --person"
        )
    return held or person, bool(held)


async def _active_people(env: Environment) -> dict[str, dict[str, Any]]:
    people: dict[str, dict[str, Any]] = {}
    after: str | None = None
    for _ in range(_MAX_PAGES):
        rows = await env.identity(
            "user", "list", {"after": after, "limit": _PAGE}, "users"
        )
        for row in rows or ():
            if row.get("kind") == "human" and row.get("status") == "active":
                people[str(row["principal_id"])] = row
        if len(rows or ()) < _PAGE:
            return people
        after = str(rows[-1]["principal_id"])
    raise CommandRefused("DIRECTORY_UNREADABLE", "the list of people is incomplete")


async def _group(env: Environment) -> dict[str, Any]:
    groups = await env.identity("access", "list_groups", None, "groups")
    return next((g for g in groups or () if g.get("group_id") == APPROVER_GROUP), {})


async def _ensure_group(env: Environment, group: Mapping[str, Any]) -> None:
    """Create the roles and the group when missing; what exists keeps its content."""
    roles = await env.identity("access", "list_roles", None, "roles")
    held = {str(role.get("role_id")) for role in roles or ()}
    for role, scopes in _ROLES.items():
        if role not in held:
            await env.identity(
                "access",
                "upsert_role",
                {
                    "role_id": role,
                    "name": role,
                    "scopes": list(scopes),
                    "graph_grants": [],
                },
                "done",
            )
    wanted = set(group.get("roles") or ()) | set(_ROLES)
    if wanted != set(group.get("roles") or ()):
        await env.identity(
            "access",
            "upsert_group",
            {
                "group_id": APPROVER_GROUP,
                "name": str(group.get("name") or APPROVER_GROUP),
                "roles": sorted(wanted),
            },
            "done",
        )


def _confirm(
    env: Environment, provider: str, subject: str, row: Mapping[str, Any]
) -> None:
    """Show whom the command is about to add and go on only when it is typed."""
    who = str(row["principal_id"])
    name = str(row.get("display_name") or row.get("username") or who)
    if not env.confirm(
        f"provider: {provider}\nsubject:  {subject}\nperson:   {who} ({name})\n"
        "This person will be able to approve every operation that needs an operator.\n"
        "Type the subject to go on: ",
        subject,
    ):
        raise CommandRefused("NOT_CONFIRMED")


async def _read_back(env: Environment, provider: str, subject: str, who: str) -> None:
    """What a decision will be judged by; a half-done change is not a success."""
    if who not in ((await _group(env)).get("members") or ()):
        raise CommandRefused("NOT_ADDED", "the group does not name the person")
    if (await _links(env, subject)).get(provider) != who:
        raise CommandRefused("NOT_ADDED", "the subject is not linked to the person")


async def add_approver(
    env: Environment, provider: str, subject: str, person: str
) -> dict[str, Any]:
    """Make ``subject`` of ``provider`` the first active person of the approver group."""
    who, linked = await _person_of(env, provider, subject, person)
    people = await _active_people(env)
    if who not in people:
        raise CommandRefused("NOT_AN_ACTIVE_PERSON", who)
    group = await _group(env)
    members = set(group.get("members") or ()) & set(people)
    if members - {who}:
        raise CommandRefused(
            "APPROVER_EXISTS",
            "the present approver approves another one: identity.groups.set_members",
        )
    _confirm(env, provider, subject, people[who])
    await _ensure_group(env, group)
    link = {"idp_id": provider, "principal_id": who, "subject": subject}
    if not linked:
        await env.identity("idp", "link", link, "done")
    await env.identity(
        "access",
        "change_membership",
        {"group_id": APPROVER_GROUP, "principal_id": who, "change": "add"},
        "done",
    )
    await _read_back(env, provider, subject, who)
    return {
        "provider": provider,
        "subject": subject,
        "person": who,
        "group": APPROVER_GROUP,
    }
