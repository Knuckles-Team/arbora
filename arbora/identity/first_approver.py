"""``arbora-identity add-approver``: the first person who may approve (ARBORA-IDENTITY-R013.4).

An approval counts only when the engine's directory names an active person of the approver
group, so a store without one can approve nothing. This command adds that one person. It
runs on the host only, with a credential made for this one run (``arbora.identity_cli``):
no served operation or connector reaches it, and the running process lacks the right. Every further
approver is added by ``identity.groups.set_members``, which the first approver approves.
When no present approver can approve any more, ``--even-if-one-exists`` adds one more person;
it removes nobody and resets no second factor.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Iterable, Mapping, Sequence
from types import MappingProxyType
from typing import Any

from arbora.identity.cli import CommandRefused, Environment

__all__ = ["APPROVER_GROUP", "add_approver", "ensure_approver_group"]

APPROVER_GROUP = "action-approvers"
logger = logging.getLogger(__name__)
#: The roles of the group and the scopes each one is created with when it is missing.
_ROLES: Mapping[str, tuple[str, ...]] = MappingProxyType(
    {"operator": (), APPROVER_GROUP: ("approvals:read", "approvals:decide")}
)
_RECOVERY_EVENT = "identity.approver.add_another"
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


async def _groups(env: Environment) -> list[Mapping[str, Any]]:
    return list(await env.identity("access", "list_groups", None, "groups") or ())


def _approver_group(groups: Sequence[Mapping[str, Any]]) -> Mapping[str, Any]:
    return next((g for g in groups if g.get("group_id") == APPROVER_GROUP), {})


async def ensure_approver_group(env: Environment) -> None:
    """The approver group with its roles, for a rule that names it."""
    await _ensure_group(env, _approver_group(await _groups(env)))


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
    if who not in (_approver_group(await _groups(env)).get("members") or ()):
        raise CommandRefused("NOT_ADDED", "the group does not name the person")
    if (await _links(env, subject)).get(provider) != who:
        raise CommandRefused("NOT_ADDED", "the subject is not linked to the person")


async def _apply(
    env: Environment, group: Mapping[str, Any], link: dict[str, str], linked: bool
) -> None:
    """Add the person of ``link`` to the group and read the result back."""
    who = link["principal_id"]
    await _ensure_group(env, group)
    if not linked:
        await env.identity("idp", "link", link, "done")
    await env.identity(
        "access",
        "change_membership",
        {"group_id": APPROVER_GROUP, "principal_id": who, "change": "add"},
        "done",
    )
    await _read_back(env, link["idp_id"], link["subject"], who)


def _name(row: Mapping[str, Any]) -> str:
    who = str(row["principal_id"])
    return f"{who} ({row.get('display_name') or row.get('username') or who})"


async def _add_another(
    env: Environment,
    group: Mapping[str, Any],
    link: dict[str, str],
    linked: bool,
    person: Mapping[str, Any],
    present: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Add one more approver on the host, recorded before it happens and told to the others."""
    who = link["principal_id"]
    listed = "".join(f"  {_name(row)}\n" for row in present)
    if not env.confirm(
        f"These people can approve already:\n{listed}"
        "Go on only when none of them can approve any more. All of them stay approvers and "
        "get a message.\n"
        f"provider: {link['idp_id']}\nsubject:  {link['subject']}\n"
        f"new:      {_name(person)}\n"
        "Type the directory id of the new approver to go on: ",
        who,
    ):
        raise CommandRefused("NOT_CONFIRMED")
    request_id = uuid.uuid4().hex
    evidence = {
        "person": who,
        "provider": link["idp_id"],
        "present_approvers": str(len(present)),
    }
    try:
        await env.record(_RECOVERY_EVENT, "reserved", request_id, evidence)
    except Exception as error:  # whatever the reason, nothing happens unrecorded
        raise CommandRefused("AUDIT_UNAVAILABLE", "nothing was changed") from error
    await _apply(env, group, link, linked)
    outcome_recorded = True
    try:
        await env.record(_RECOVERY_EVENT, "ok", request_id, evidence)
    except (
        Exception
    ):  # the person is added; the present approvers still get their message
        logger.warning("the outcome of add-approver is not recorded", exc_info=True)
        outcome_recorded = False
    text = f"{who} was added as an approver on the host. If you did not expect this, act now."
    ids = [str(row["principal_id"]) for row in present]
    return {
        "not_notified": [one for one in ids if not env.notify(one, text)],
        "outcome_recorded": outcome_recorded,
    }


def _approves(entry: Mapping[str, Any]) -> bool:
    """Whether a person or a group holds a role that approves, or is the group for it."""
    named = entry.get("group_id") == APPROVER_GROUP
    return named or not set(_ROLES).isdisjoint(entry.get("roles") or ())


def _members_of(groups: Iterable[Mapping[str, Any]]) -> set[str]:
    return set().union(*(group.get("members") or () for group in groups))


def _others(
    people: Mapping[str, dict[str, Any]], groups: Sequence[Mapping[str, Any]], who: str
) -> list[dict[str, Any]]:
    """The other people who can approve now, as the approval check counts them.

    A role of their own counts, and a role through any group.
    """
    direct = (one for one, row in people.items() if _approves(row))
    able = _members_of(filter(_approves, groups)).union(direct)
    return [people[one] for one in sorted(able & set(people) - {who})]


async def add_approver(
    env: Environment,
    provider: str,
    subject: str,
    person: str,
    even_if_one_exists: bool = False,
) -> dict[str, Any]:
    """Make ``subject`` of ``provider`` an active person of the approver group."""
    who, linked = await _person_of(env, provider, subject, person)
    people = await _active_people(env)
    if who not in people:
        raise CommandRefused("NOT_AN_ACTIVE_PERSON", who)
    groups = await _groups(env)
    group = _approver_group(groups)
    members = set(group.get("members") or ()) & set(people)
    link = {"idp_id": provider, "principal_id": who, "subject": subject}
    added = {
        "provider": provider,
        "subject": subject,
        "person": who,
        "group": APPROVER_GROUP,
    }
    present = _others(people, groups, who)
    if not present:
        _confirm(env, provider, subject, people[who])
        await _apply(env, group, link, linked)
        return added
    _refuse_unasked(even_if_one_exists, who, members)
    return {
        **added,
        **await _add_another(env, group, link, linked, people[who], present),
    }


def _refuse_unasked(even_if_one_exists: bool, who: str, members: set[str]) -> None:
    """Refuse one more approver unless the option asks for it and it changes something."""
    if not even_if_one_exists:
        raise CommandRefused(
            "APPROVER_EXISTS",
            "the present approver approves another one: identity.groups.set_members; "
            "if no approver can approve any more, use --even-if-one-exists",
        )
    if who in members:
        raise CommandRefused("APPROVER_ALREADY", who)
