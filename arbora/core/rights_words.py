"""Operations and tools that change who may do what (ARBORA-OPS-R918.29.3).

The bypass never covers them: a run that could give rights to somebody would outlive the
mode that let it. An own operation is known by its id. A connector tool is known by its
name and by what its arguments choose, so it asks once too often rather than too little.
"""

from __future__ import annotations

from typing import Any

from arbora.core.tool_words import chosen_words

__all__ = ["RIGHTS_OPERATIONS", "is_rights_operation", "names_rights"]

#: The beginnings of the ids: people and rights, approvals and their rules, what a person
#: decides about a proposal, a link or the promotion of a skill, what is trusted, an agent
#: that somebody stopped, secrets, and the settings of arbora.
RIGHTS_OPERATIONS = (
    "access.",
    "access_request.",
    "agents.autonomy.lift",
    "approvals.",
    "catalog.trust_flag.",
    "decide.recommendation.",
    "eg.graph.PolicyEvolution",
    "eg.identity.",
    "eg.security.",
    "entity.approve_link",
    "identity.",
    "messaging.links.revoke",
    "ops.config.",
    "policy.",
    "roles.settings.",
    "secrets.",
    "skills.tier.",
    "wire_access.",
    "write_back.",
)

_RIGHTS = frozenset(
    "acl admin admins collaborator collaborators credential credentials key keys member "
    "members membership passwd password passwords permission permissions role roles "
    "secret secrets token tokens user users".split()
)


def is_rights_operation(op_id: str) -> bool:
    return op_id.startswith(RIGHTS_OPERATIONS)


def names_rights(tool: str, arguments: Any) -> bool:
    """Whether the call is about people, roles, keys or passwords by its words."""
    return not _RIGHTS.isdisjoint(chosen_words(tool, arguments))
