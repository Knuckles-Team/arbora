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
from arbora.api.invoke.steps import AnonymousCaller
from arbora.run_origin import in_agent_run
from arbora.security.operation_result import OpError

__all__ = ["ATTENDED_OPERATIONS", "attended_refusal", "with_own_client"]

ATTENDED_OPERATIONS = frozenset(
    {
        "access.elevation.approve",
        "access_request.decide",
        "approvals.receipt.issue",
        "approvals.rules.remove",
        "approvals.rules.set",
        "decide.recommendation.approve",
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
        "secrets.sync",
        "write_back.proposal.approve",
    }
)
#: The approval check judges the client of a decision itself; a denial needs none.
_DECIDE = "approvals.decide"


def with_own_client(op_id: str, caller: Any, *, nested: bool) -> Any:
    """``caller`` without its client, unless this is the operation that the client asked for."""
    if caller is None or not caller.client:
        return caller
    personal = op_id == _DECIDE or op_id in ATTENDED_OPERATIONS
    if personal and not nested and not in_agent_run():
        return caller
    return replace(caller, client="")


def attended_refusal(op_id: str, caller: Any, config: Any) -> OpError | None:
    """Why ``caller`` may not carry out an attended operation, or ``None``."""
    if op_id not in ATTENDED_OPERATIONS or isinstance(caller, AnonymousCaller):
        # Without sign-in the operator's own policy entry admits each effect.
        return None
    fresh = Way(mfa_at_ms=caller.mfa_at_ms).fresh(int(time.time() * 1000))
    refusal = way_refusal(approval_clients(config), caller.client, fresh=fresh)
    return None if refusal is None else OpError("POLICY_DENIED", refusal.details())
