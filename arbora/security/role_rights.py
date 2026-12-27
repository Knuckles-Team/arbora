"""The rights of each role, derived from the operations' own declarations (ARBORA-IDENTITY-R050).

The gate compares rights exactly, so a role that lacks one right loses every operation that
declares it. A list written by hand is therefore wrong at the next operation. Here the class
of a right (``user``, ``domain``, ``admin``, ``approver``, ``service-only``) and the
operations that declare it decide who holds it. Only the exceptions are named, each with its
reason. The module imports no operation: the caller passes the registry.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from types import MappingProxyType
from typing import Protocol

__all__ = [
    "ADMINISTRATOR",
    "ASSISTANT",
    "EDITOR",
    "PERSON",
    "ROLES",
    "refusal_reason",
    "role_rights",
]

PERSON, EDITOR, ADMINISTRATOR = "person", "editor", "administrator"
#: A person's coding assistant that signs in as a service of its own. The operator gives
#: these rights at the identity provider to exactly one named client, and never to the role
#: of a person; the setup writes no such role.
ASSISTANT = "assistant"
ROLES = (PERSON, EDITOR, ADMINISTRATOR, ASSISTANT)


class Operation(Protocol):
    """What this module reads of an operation."""

    @property
    def scopes(self) -> frozenset[str]: ...

    @property
    def effect(self) -> str: ...


#: Rights of the class ``user`` that only the administrator holds. A new right of that class
#: goes to every editor, unless it is named here.
ADMINISTRATOR_ONLY: Mapping[str, str] = MappingProxyType(
    {
        "agent:decision-write": "writes policies and approves their review",
        "agent:pack-control": "decides which agent packs run",
        "cluster:placement-read": "shows how the servers are built",
        "cluster:topology-read": "shows how the servers are built",
        "knowledge:approve": "approves shared knowledge",
        "knowledge:curate": "decides what becomes shared knowledge",
        "query:nl:certify": "certifies a query for everybody",
        "registry:write": "changes which servers and peers are trusted",
        "request:cancel": "ends an own running request of the engine",
        "security:read": "shows the open security findings of the whole tenant",
        "service:control": "steers the engine for everybody",
        "service:read": "shows the state and the load of the engine",
        "sessions:read": "shows the sessions of everybody, with times and costs",
        "skills:review": "publishes a skill to a higher tier",
        "webui:maintainer": "maintains the web page for everybody",
        "worker:register": "registers a machine that carries out work",
    }
)
#: Reading rights that a person and an assistant do not hold, but an editor does.
EDITOR_READS: Mapping[str, str] = MappingProxyType(
    {"usage:read": "shows what other people of the tenant spend"}
)
#: Rights that no role of a person holds, although their class would allow it.
NO_ROLE: Mapping[str, str] = MappingProxyType(
    {
        "finance:propose-order": "moves money: given to one person by name",
        "governance:propose": "proposes governed changes: arbora's own process only",
        "trace:read-content": "shows what other people wrote: given by name",
    }
)
#: What changes data and is still everybody's, because it changes only the person's own.
OWN_DATA: Mapping[str, str] = MappingProxyType(
    {
        "chats:own": "the person's own chats",
        "identity:self": "the person's own account",
        "kv:write": "the person's own memory and page layout",
        "mcp:delegate": "calls of tools, each judged by the tool's own rule",
        "profile:write": "the person's own profile",
        "rbac:elevation": "asks for more rights; somebody else decides",
        "work:submit": "the person's own work items",
        "work:write": "the person's own work items",
    }
)
#: Rights that the engine checks inside a call and that no operation declares.
UNDECLARED: Mapping[str, str] = MappingProxyType(
    {
        "admin:fleet-catalog": "changes a server that somebody else registered",
        "kv:shared:write": "writes shared records",
        "service:control": "ends a running request of somebody else",
    }
)
#: What an assistant changes in everyday work.
ASSISTANT_WORK = frozenset(
    {
        "ingest:write", "kg:write", "kv:write", "mcp:delegate", "source:ingest",
        "work:write",
    }
)  # fmt: skip

#: Why a class is closed to a role. The engine itself enforces the first two.
_CLOSED_TO_ALL = MappingProxyType(
    {
        "service-only": "only a service may hold this right",
        "approver": "held only through its approver group",
    }
)
_CLOSED_BELOW_ADMINISTRATOR = MappingProxyType(
    {"admin": "administration", "domain": "belongs to one domain"}
)


def _reads_only(operations: Iterable[Operation]) -> frozenset[str]:
    """The declared rights whose operations all only read."""
    declared: set[str] = set()
    changing: set[str] = set()
    for operation in operations:
        declared |= operation.scopes
        if operation.effect != "read":
            changing |= operation.scopes
    return frozenset(declared - changing)


def _available(
    operations: Iterable[Operation], classes: Mapping[str, str]
) -> dict[str, frozenset[str]]:
    """Class to the rights that a role may hold at all."""
    declared = frozenset().union(*(operation.scopes for operation in operations))
    offered = (declared | set(UNDECLARED)) - set(NO_ROLE)
    return {
        scope_class: frozenset(s for s in offered if classes.get(s) == scope_class)
        for scope_class in ("user", "domain", "admin")
    }


def role_rights(
    operations: Iterable[Operation], classes: Mapping[str, str]
) -> dict[str, tuple[str, ...]]:
    """Role name to its sorted rights. Every right is one that the engine serves."""
    operations = tuple(operations)
    of = _available(operations, classes)
    editor = of["user"] - set(ADMINISTRATOR_ONLY)
    reading = (editor & _reads_only(operations)) - set(EDITOR_READS)
    rights = {
        PERSON: reading | (editor & set(OWN_DATA)),
        EDITOR: editor,
        ADMINISTRATOR: of["user"] | of["domain"] | of["admin"],
        # The engine admits no service to a right of the classes admin and approver.
        ASSISTANT: reading | (editor & ASSISTANT_WORK),
    }
    return {role: tuple(sorted(rights[role])) for role in ROLES}


def refusal_reason(role: str, scope: str, classes: Mapping[str, str]) -> str:
    """Why ``role`` does not hold ``scope``; empty when no reason is known."""
    scope_class = classes.get(scope, "")
    reason = NO_ROLE.get(scope) or _CLOSED_TO_ALL.get(scope_class, "")
    if reason or role == ADMINISTRATOR:
        return reason
    reason = ADMINISTRATOR_ONLY.get(scope) or _CLOSED_BELOW_ADMINISTRATOR.get(
        scope_class, ""
    )
    if reason or role == EDITOR:
        return reason
    return EDITOR_READS.get(scope, "changes data that everybody shares")
