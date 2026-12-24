"""Action approvals as engine ``action.approval`` control leases.

The engine owns the approval record (ARBORA-IDENTITY-R019.8/.9). It reserves
``ActionApproval`` rows for its native control-lease path and refuses a
generic node write of one, so an approval is filed with ``IssueControlLease``,
listed with ``ListControlLeases`` and decided with ``TransitionControlLease``:
``active`` is pending, ``consumed`` is approved, ``revoked`` is denied.

Items are filed and judged through ``arbora.api.ops.approval_host`` and decided by
``approvals.decide``; this module only names the lease and projects it.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

__all__ = [
    "ACTION_APPROVAL_KIND",
    "APPROVAL_ID_PREFIX",
    "APPROVAL_LIFETIME_MS",
    "HUMAN_GRANT_KIND",
    "approval_lease_to_props",
]

#: The control-lease ``kind`` of an action approval. The engine's governed
#: schema repair reads approvals of this same kind.
ACTION_APPROVAL_KIND = "action.approval"
#: The kind of a grant that a person gave to a waiting run.
HUMAN_GRANT_KIND = "arbora.human_grant"
#: Every approval lease id starts with this prefix.
APPROVAL_ID_PREFIX = "action_approval:"
#: An approval lives 24 hours from filing: the engine's maximum lease span.
APPROVAL_LIFETIME_MS = 24 * 60 * 60 * 1000
#: Lifecycle fields every control lease view carries. The lease ``kind`` is
#: projected as ``lease_kind``: ``kind`` stays the held action's kind.
_LEASE_FIELDS = (
    "lease_id",
    "status",
    "revision",
    "issued_at_ms",
    "expires_at_ms",
    "hard_expires_at_ms",
)


def approval_lease_to_props(lease: Mapping[str, Any]) -> dict[str, Any]:
    """Project one ``action.approval`` lease to its public properties.

    Starts from the grant (the held request: ``kind`` is the action kind),
    then layers the lifecycle fields, ``lease_kind`` and ``id`` (the lease
    id) on top. Never mutates ``lease``.
    """
    grant = lease.get("grant")
    props: dict[str, Any] = dict(grant) if isinstance(grant, Mapping) else {}
    for field_name in _LEASE_FIELDS:
        if field_name in lease:
            props[field_name] = lease[field_name]
    if "kind" in lease:
        props["lease_kind"] = lease["kind"]
    if "lease_id" in lease:
        props["id"] = lease["lease_id"]
    return props
