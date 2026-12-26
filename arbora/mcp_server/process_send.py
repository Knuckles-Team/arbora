"""Questions that arbora itself asks the engine (ARBORA-OPS-R036.2)."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Mapping
from types import MappingProxyType
from typing import Any

from arbora.core.own_question import OwnQuestionRefused

__all__ = [
    "PROCESS_METHODS",
    "PROCESS_NAMESPACES",
    "PROCESS_READS",
    "process_sender",
    "require_own",
]

logger = logging.getLogger(__name__)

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


#: Methods of which the process sends only these operations: the check of an agent before its
#: run (``a2a/agent_start.py``, ``a2a/template_start.py``) and the record of its own use
#: cases (``usecase/workflow_records.py``). The name of the operation stands in ``op`` under
#: the given field. Each other operation of the method belongs to the caller.
PROCESS_READS = MappingProxyType(
    {
        "AgentLibrary": ("operation", frozenset({"current"})),
        "AgentComponent": ("op", frozenset({"content", "current", "history"})),
        "AgentTemplate": ("op", frozenset({"current"})),
        # The use cases as workflows: arbora writes its own catalogue (ARBORA-FLEET-R099.6).
        "WorkflowRegistry": ("op", frozenset({"register"})),
    }
)


#: The key-value methods that the process sends, and the one namespace they may name: the
#: signs of life of the arbora processes (``fleet/model_processes.py``).
PROCESS_NAMESPACES = MappingProxyType(
    dict.fromkeys(("KvDelete", "KvPut", "KvScan"), "model.process")
)


def _is_own(method: str, params: Mapping[str, Any]) -> bool:
    return method in PROCESS_METHODS or _reads_or_signs(method, params)


def _reads_or_signs(method: str, params: Mapping[str, Any]) -> bool:
    if method in PROCESS_NAMESPACES:
        return bool(params.get("namespace") == PROCESS_NAMESPACES[method])
    field, reads = PROCESS_READS.get(method, ("", frozenset()))
    op = params.get("op")
    return isinstance(op, Mapping) and op.get(field) in reads


def _named(method: str, params: Mapping[str, Any]) -> str:
    """The method, with its operation when it is one of several."""
    op = params.get("op")
    if not isinstance(op, Mapping):
        return method
    field, _ = PROCESS_READS.get(method, ("op", None))
    return f"{method} {op.get(field, '')}".strip()


def require_own(method: str, params: Mapping[str, Any]) -> None:
    if not _is_own(method, params):
        asked = _named(method, params)
        logger.error("a fault of arbora: its process may not ask %s", asked)
        raise OwnQuestionRefused(asked)


def process_sender(
    pool: Any, connect_context: Callable[[str], Any], graph: str
) -> Callable[[str, dict[str, Any], str], Awaitable[Any]]:
    """Send as the process, also while a person's or an agent's call is running.

    The engine names the asker in its record, and arbora refuses a record that names
    anybody else. A handler runs with the authority of its caller, so the process has to
    state its own authority for each question. The caller's holds again afterwards.
    """

    async def send(method: str, params: dict[str, Any], tenant: str) -> Any:
        require_own(method, params)
        from medulla.generated import send_by_id

        async with pool.bind(connect_context(tenant), graph) as client:
            return await send_by_id(client, method, params, graph)

    return send
