"""Compose the approval proofs of one host (ARBORA-FLEET-R103).

A host without connector identities composes none: its connectors get the bare approval
reference, and the redemption route does not exist.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from arbora.api.domain.fleet.approval_proof_models import ApprovedPlan
from arbora.api.domain.fleet.approval_scope import PROOFS_BINDING
from arbora.core.settings import RuntimeConfig
from arbora.fleet.approval_proof import ApprovalProofs
from arbora.security.connector_identity import connector_identities

__all__ = ["LateApprovals", "with_approval_proofs"]


class LateApprovals:
    """The host's approval check, bound once the operation services exist."""

    def __init__(self) -> None:
        self._services: Any = None

    def bind(self, services: Any) -> None:
        self._services = services

    async def approved(self, plan: ApprovedPlan) -> Any:
        """The person whose approval ``plan`` was consumed under; raises without one."""
        from dataclasses import replace

        from arbora.api.invoke.gate_class import resolve_gate

        if self._services is None:
            raise RuntimeError("the approval check is not composed")
        judged = plan.action_class or plan.binding.op_id
        gate = await resolve_gate(self._services.gate_reader, judged, plan.tenant)
        if judged != plan.binding.op_id:
            gate = replace(gate, subject=judged)
        return await self._services.plans.approval_of(plan.plan_ref, plan.binding, gate)


async def _registration(name: str) -> Any:
    """The engine's record of the server, read for this question."""
    from arbora.fleet.server_admin import server_admin

    admin = server_admin()
    if admin is None:
        raise RuntimeError("the server registry is not composed")
    return await admin.registration(name)


def with_approval_proofs(
    bindings: Mapping[str, Any] | None, config: RuntimeConfig, leases: Any
) -> tuple[Mapping[str, Any] | None, LateApprovals | None]:
    """Bind the proofs when the deployment names connector identities."""
    if bindings is None:
        return None, None
    identities = connector_identities(config)
    if identities is None:
        return bindings, None
    late = LateApprovals()
    proofs = ApprovalProofs(
        leases=leases,
        identities=identities,
        registration=_registration,
        approved=late.approved,
    )
    return {**bindings, PROOFS_BINDING: proofs}, late
