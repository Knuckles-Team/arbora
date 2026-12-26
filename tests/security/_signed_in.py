"""A person who signed in at a provider and may decide every approval."""

from __future__ import annotations

import time
from dataclasses import replace

from arbora.security.actor_context import (
    ActorContext,
    ActorType,
    CredentialLease,
    SessionUse,
)
from arbora.security.scope_registry import approver_groups, scope_classes
from arbora.security.session import GraphSession

#: Each scope that decides, and each built-in group that stands for one.
DECIDING = (
    frozenset(name for name, kind in scope_classes().items() if kind == "approver")
    | frozenset(approver_groups().values())
    | {"catalog:access-decide", "knowledge:approve", "skills:review"}
)


def approver(tenant: str = "tenant:one") -> GraphSession:
    actor = ActorContext(
        actor_id="person:one",
        actor_type=ActorType.HUMAN,
        roles=("kg:read", *sorted(DECIDING), "operator"),
        groups=("staff", *sorted(approver_groups().values())),
        tenant_id=tenant,
        authenticated=True,
        credential_lease=CredentialLease(int(time.time()) + 3600),
        used_by=SessionUse.REQUEST,
    )
    scopes = {n for n, kind in scope_classes().items() if kind in {"user", "approver"}}
    scopes |= {"catalog:access-decide", "skills:review"}
    return replace(
        GraphSession(actor=actor, tenant=tenant, graph="graph:one"),
        scopes=frozenset(scopes),
        policy_version="policy:one",
        audience="arbora",
    )
