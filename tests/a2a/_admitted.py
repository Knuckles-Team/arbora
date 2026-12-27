"""The engine's record that each run of a tenant was admitted, for tests of what follows."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from arbora.a2a.run_delegation import AGENT_RUN_KIND, run_delegation_id

#: Longer than any run of a test.
_LATER_MS = 4_000_000_000_000


def admitted_in(
    tenant: str, principal: str = "", operations: tuple[str, ...] = ()
) -> Callable[[str], Awaitable[dict[str, Any]]]:
    """``GetDelegationRecord`` where every run holds a delegation of ``principal``."""

    async def read(delegation_id: str) -> dict[str, Any]:
        record = {
            "tenant": tenant,
            "principal": principal,
            "run_id": delegation_id.removeprefix(run_delegation_id("")),
            "kind": AGENT_RUN_KIND,
            "operations": list(operations),
            "expires_at": _LATER_MS,
            "revoked_at": None,
        }
        return {
            "record": record,
            "standing": "active",
            "principal_active": True,
            "holds_tool_scope": True,
        }

    return read
