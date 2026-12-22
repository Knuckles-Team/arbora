"""Operations that a person carries out on their own page (ARBORA-OPS-R918.27).

With these somebody approves something, or changes which servers and tools arbora trusts. A
call counts only as the outermost operation of an HTTP request whose own token names an
approval client, or with a fresh second factor. An agent that works under the person's login
can not make one, neither directly nor through another operation.
"""

from __future__ import annotations

import time
from dataclasses import replace
from typing import Any

from arbora.access.approval_clients import approval_clients, way_refusal
from arbora.access.approval_decision import Way
from arbora.api.invoke.action_class import CALLED_TOOL_OPERATION
from arbora.api.invoke.steps import AnonymousCaller
from arbora.run_origin import in_agent_run
from arbora.security.operation_result import OpError

__all__ = ["ATTENDED_OPERATIONS", "attended_refusal", "own_factor", "with_own_client"]

#: A test goes through every served operation: one that changes trust, rights, admission or
#: an approval is here, or it is named there with the reason why not.
ATTENDED_OPERATIONS = frozenset(
    {
        "a2a.peer.register",
        "access.elevation.approve",
        "access_request.decide",
        "apps.admit",
        "approvals.receipt.issue",
        "approvals.rules.remove",
        "approvals.rules.set",
        "decide.recommendation.approve",
        "eg.cluster.RegisterServer",
        "eg.coordination.ApproveSourceQuery",
        "eg.graph.FinanceOrderPromote",
        "eg.ingestion.LandingPolicyPut",
        "eg.ingestion.ProjectModeSet",
        "eg.security.RbacElevation",
        "eg.storage.AccessRequestDecide",
        "federation.sources.share",
        "finance.delegation.grant",
        "fleet.server.admit",
        "fleet.server.disable",
        "fleet.server.enable",
        "fleet.server.register",
        "fleet.server.remove",
        "fleet.server.update",
        "fleet.servers.register",
        "fleet.servers.remove",
        "fleet.servers.update",
        "fleet.skills.toggle",
        "fleet.tools.toggle",
        "policy.bundle.bind",
        "policy.create",
        "policy.source.bind",
        "policy.update",
        "project.mode.set",
        "secrets.sync",
        "write_back.proposal.approve",
    }
)
#: The approval check judges the client of a decision itself; a denial needs none.
_PERSONAL = ATTENDED_OPERATIONS | {"approvals.decide"}
#: Operations whose caller gets a connector's answer directly, or no value of it at all:
#: ``secrets.sync`` copies between stores and answers with names only.
_DIRECT = frozenset({CALLED_TOOL_OPERATION, "secrets.sync"})


def with_own_client(op_id: str, caller: Any, *, nested: bool) -> Any:
    """``caller`` as this operation may see it.

    Only the operation that the caller asked for keeps the client and the word that it is
    the caller's own request, and only where a person approves something or changes trust.
    Nothing inside another operation or an agent run keeps either.
    """
    if caller is None:
        return caller
    asked = caller.own_request and not nested and not in_agent_run()
    personal = asked and op_id in _PERSONAL
    return replace(
        caller,
        own_request=personal,
        client=caller.client if personal else "",
        direct=asked and op_id in _DIRECT,
    )


def own_factor(caller: Any) -> int | None:
    """When the person entered a second factor, for their own request in a session only."""
    if caller.credential_kind == "session" and caller.own_request:
        return caller.mfa_at_ms
    return None


def attended_refusal(op_id: str, caller: Any, config: Any) -> OpError | None:
    """Why ``caller`` may not carry out an attended operation, or ``None``."""
    if op_id not in ATTENDED_OPERATIONS or isinstance(caller, AnonymousCaller):
        # Without sign-in the operator's own policy entry admits each effect.
        return None
    fresh = Way(mfa_at_ms=own_factor(caller)).fresh(int(time.time() * 1000))
    refusal = way_refusal(approval_clients(config), caller.client, fresh=fresh)
    return None if refusal is None else OpError("POLICY_DENIED", refusal.details())
