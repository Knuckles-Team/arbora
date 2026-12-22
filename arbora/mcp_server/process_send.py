"""Questions that arbora itself asks the engine (ARBORA-OPS-R036.2)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

__all__ = ["PROCESS_METHODS", "process_sender"]

#: Arbora's own questions (verdict, approval rules, resource gate) and its own records
#: (rule seeds, team coordination, critique of a held output). Beside them the receipt of a
#: credential that arbora gave to a connector (``gateway/credential_engine.py``), the limits
#: that the capacity controller sets (``fleet/capacity_binding.py``), and the staging of a
#: changeset for the tenant of its run (``agent_host/changeset_seams.py``). Nothing else goes
#: out as the process: any other method belongs to the caller and needs the caller's right.
PROCESS_METHODS = frozenset(
    {
        "ApprovalGateResolve",
        "BatchUpdate",
        "BlobBegin",
        "BlobChunkPut",
        "BlobCommit",
        "CapacityStatus",
        "CheckResourceAccess",
        "CompareAndSetNodeFields",
        "CreateNodeIfAbsent",
        "CredentialReceipt",
        "Decide",
        "DecisionEval",
        "GetNodePropertiesBatch",
        "GetNodesByLabel",
        "ThrottleCapacityCell",
        "UpdateCapacityCell",
    }
)


def _require_own(method: str) -> None:
    if method not in PROCESS_METHODS:
        raise PermissionError(f"the process does not send {method}")


def process_sender(
    pool: Any, connect_context: Callable[[str], Any], graph: str
) -> Callable[[str, dict[str, Any], str], Awaitable[Any]]:
    """Send as the process, also while a person's or an agent's call is running.

    The engine names the asker in its record, and arbora refuses a record that names
    anybody else. A handler runs with the authority of its caller, so the process has to
    state its own authority for each question. The caller's holds again afterwards.
    """

    async def send(method: str, params: dict[str, Any], tenant: str) -> Any:
        _require_own(method)
        from medulla.generated import send_by_id

        async with pool.bind(connect_context(tenant), graph) as client:
            return await send_by_id(client, method, params, graph)

    return send
