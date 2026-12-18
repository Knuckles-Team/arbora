"""Exec rights and terminal receipts (ARBORA-OPS-R946.3).

An exec operation or exec channel needs scope ``workspace:exec`` and a ``Trusted`` workspace.
A foreign workspace (one the caller does not own, reached through a share grant) also needs
an active elevation lease. Arbora keeps no lease record: it reads the caller's elevations
through the existing access service. The host records the terminal events; the door pulls
them through the host tool ``workspace_audit_list`` and writes one receipt in the identity
audit chain for each ``terminal.open`` and ``terminal.close`` event (the event id is its
idempotency key). A receipt holds principal, workspace, kind and exit status. It holds no
input bytes and no output.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
from collections.abc import Mapping
from typing import Any, Protocol

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops.workspace_host import workspace_host
from arbora.api.ops.workspace_models import Workspace

EXEC_SCOPE = "workspace:exec"
TRUSTED = "Trusted"
RECEIPT_KINDS = frozenset({"terminal.open", "terminal.close"})
#: The elevation scope a foreign workspace's lease names: the graph is the workspace.
LEASE_GRAPH_PREFIX = "workspace:"


class WorkspaceLeases(Protocol):
    async def active(self, context: Any, workspace_id: str) -> bool: ...


class ElevationLeases:
    """The caller's active, unexpired elevation naming the workspace (write action)."""

    async def active(self, context: Any, workspace_id: str) -> bool:
        from arbora.api.ops.access_service import _elevations

        graph = f"{LEASE_GRAPH_PREFIX}{workspace_id}"
        for view in await _elevations(context).list_elevations():
            if (
                str(view.status) == "active"
                and view.remaining_ms > 0
                and any(s.graph == graph and s.action == "write" for s in view.scopes)
            ):
                return True
        return False


async def require_exec_rights(context: Any, workspace_id: str) -> Workspace:
    """Scope, trust and (for a foreign workspace) a lease, else the typed refusal."""
    caller = context.caller
    if EXEC_SCOPE not in caller.effective_scopes:
        raise OperationRefused("SCOPE_REQUIRED", {"missing_scopes": [EXEC_SCOPE]})
    raw = await workspace_host(context).call(
        "workspace_get", {"workspace_id": workspace_id}
    )
    try:
        record = Workspace.model_validate(raw)
    except ValueError:
        raise OperationRefused("RECORD_INVALID") from None
    if record.trust != TRUSTED:
        raise OperationRefused("WORKSPACE_TRUST_REQUIRED")
    if record.owner != caller.principal:
        leases = context.services.get("workspace_leases") or ElevationLeases()
        if not await leases.active(context, workspace_id):
            raise OperationRefused("TERMINAL_ELEVATION_REQUIRED")
    return record


class ReceiptChain(Protocol):
    async def write(
        self, context: Any, receipt: Mapping[str, Any], event_id: str
    ) -> None: ...


class IdentityAuditChain:
    """The identity audit chain through the engine's ``AuditAppend``, once per event id."""

    async def write(
        self, context: Any, receipt: Mapping[str, Any], event_id: str
    ) -> None:
        from arbora.api.invoke.eg_audit import EgAuditAdapter
        from arbora.api.registry import AuditClass

        caller = dataclasses.replace(
            context.caller,
            request_id=hashlib.sha256(event_id.encode()).hexdigest()[:48],
        )
        digest = hashlib.sha256(
            json.dumps(receipt, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        event = {
            "op": f"workspace.{receipt['event']}",
            "surface": "http",
            "tenant": caller.tenant,
            "principal": caller.principal,
            "plan_digest": digest,
            "request_id": caller.request_id,
            "result_status": "OK",
        }

        async def factory(_tenant: str) -> Any:
            return context.client

        adapter = EgAuditAdapter(client_factory=factory)
        event["audit_ref"] = await adapter.preflight(
            event, AuditClass.IDENTITY_CHAIN, caller
        )
        await adapter.write(event, AuditClass.IDENTITY_CHAIN, caller)


async def write_terminal_receipts(context: Any, workspace_id: str) -> int:
    """Pull the host's terminal events and write one receipt for each. Returns the count.

    The chain answers a repeated event id with its first receipt, so a pull that starts
    from the first event again writes nothing twice.
    """
    host = workspace_host(context)
    chain = context.services.get("workspace_receipts") or IdentityAuditChain()
    written, cursor = 0, None
    while True:
        page = await host.call(
            "workspace_audit_list",
            {"workspace_id": workspace_id, **({"cursor": cursor} if cursor else {})},
        )
        for event in page.get("events") or ():
            if event.get("kind") not in RECEIPT_KINDS:
                continue
            receipt = {
                "event": event["kind"],
                "principal": str(event.get("principal", "")),
                "workspace_id": workspace_id,
                "channel_kind": "terminal",
                "exit_status": event.get("exit_status"),
            }
            await chain.write(context, receipt, str(event["event_id"]))
            written += 1
        cursor = page.get("next_cursor")
        if not cursor:
            return written
