"""The names of the finance delegation grant (ARBORA-DATA-MARKET-R002).

An owner's delegation to the scheduler is one engine resource grant on the resource
``finance-delegation:<owner>``; these are the only names both the writer
(``finance.delegation.grant``) and the reader (the schedule host) share.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from typing import Any

__all__ = [
    "DELEGATION_PROTOCOL",
    "delegation_grant_id",
    "delegation_holds",
    "delegation_resource",
]

#: The engine protocol the delegation is recorded under (finance data is graph data).
DELEGATION_PROTOCOL = "knowledge"


def delegation_resource(owner: str) -> str:
    return f"finance-delegation:{owner}"


def delegation_grant_id(owner: str, grant: str) -> str:
    return f"finance-delegation:{owner}:{grant}"


#: ``(method, params)`` to the engine, answers decoded.
Wire = Callable[[str, dict[str, Any]], Awaitable[Any]]


async def delegation_holds(wire: Wire, agent: str, owner: str, grant: str) -> bool:
    """Whether the engine's resource grant ledger lets ``agent`` act for ``owner``.

    The engine decides; no local grant stands in. A pinned release without
    ``CheckResourceAccess`` refuses ``UNAVAILABLE`` naming the method (PIN-LAG).
    """

    answer = await wire(
        "CheckResourceAccess",
        {
            "agent_id": agent,
            "resource_ref": delegation_resource(owner),
            "protocol": DELEGATION_PROTOCOL,
            "operation": grant,
        },
    )
    return isinstance(answer, Mapping) and answer.get("allow") is True
