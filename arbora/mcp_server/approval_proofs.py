"""Compose how one host hands approvals to its connectors (ARBORA-FLEET-R103).

Every host signs vouchers for the connectors that share a key with it. Only a host with
connector identities also issues proofs and has the redemption route.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from arbora.access.approval_refusal import ApprovalRefusal
from arbora.api.domain.fleet.approval_proof_models import ApprovedPlan
from arbora.api.domain.fleet.approval_scope import PROOFS_BINDING, VOUCHERS_BINDING
from arbora.core.settings import RuntimeConfig
from arbora.fleet.approval_proof import ApprovalProofs
from arbora.fleet.approval_voucher import ApprovalVouchers
from arbora.security.connector_identity import connector_identities

__all__ = ["LateApprovals", "with_approval_proofs"]


async def _gate_of(services: Any, plan: ApprovedPlan) -> Any:
    """The gate that judged the plan: of its action class, or of its operation.

    Raises:
        GateUnreadable: nobody can say which rule holds now, so no approval counts.
    """
    from dataclasses import replace

    from arbora.api.invoke.gate_class import current_gate

    own = plan.binding.op_id
    judged = plan.action_class or own
    gate = await current_gate(services.gate_reader, judged, plan.tenant)
    return gate if judged == own else replace(gate, subject=judged)


async def _still_left_to_arbora(answer: Any, plan: ApprovedPlan) -> None:
    """Refuse what arbora approved by itself and may not approve any more."""
    if answer.standing and not await plan.left_to_arbora():
        raise ApprovalRefusal("APPROVAL_REQUIRED", "only_a_person_approves")


class LateApprovals:
    """The host's approval check, bound once the operation services exist."""

    def __init__(self) -> None:
        self._services: Any = None

    def bind(self, services: Any) -> None:
        self._services = services

    async def approved(self, plan: ApprovedPlan) -> Any:
        """The person whose approval ``plan`` was consumed under; raises without one."""
        if self._services is None:
            raise RuntimeError("the approval check is not composed")
        gate = await _gate_of(self._services, plan)
        answer = await self._services.plans.approval_of(
            plan.plan_ref, plan.binding, gate, plan.session
        )
        await _still_left_to_arbora(answer, plan)
        return answer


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
    """Bind the vouchers, and the proofs when the deployment names identities."""
    if bindings is None:
        return None, None
    late = LateApprovals()
    shared: dict[str, Any] = {
        "leases": leases,
        "registration": _registration,
        "approved": late.approved,
    }
    bound = {**bindings, VOUCHERS_BINDING: ApprovalVouchers(**shared)}
    identities = connector_identities(config)
    if identities is not None:
        bound[PROOFS_BINDING] = ApprovalProofs(identities=identities, **shared)
    return bound, late
