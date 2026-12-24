"""Give a host's action policy the one approval check (ARBORA-IDENTITY-R019.8).

The serving process binds the check it already composed. A one-shot command has no served
invocation, so it composes the same check over its own process session: an action it holds
appears in the inbox, and the next run finds the approval.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from arbora.access.action_policy import ActionPolicies
from arbora.api.ops.action_approvals import ActionApprovals
from arbora.api.ops.approval_host import Approvals
from arbora.api.ops.approval_ports import (
    ExpectedGrants,
    ProcessKeyValues,
    compose_approval_authority,
)
from arbora.core.settings import RuntimeConfig

__all__ = ["bind_action_approvals", "one_shot_action_policies"]


def bind_action_approvals(
    action_policies: ActionPolicies,
    approvals: Approvals | None,
    *,
    leases: Any,
    session: Callable[[], Any],
    runtime: Any,
    graph: str,
) -> None:
    """Bind the host's approval check; without one the policy holds nothing."""
    if approvals is None:
        return
    action_policies.bind_approvals(
        ActionApprovals(
            approvals,
            leases=leases,
            spent=lambda tenant: ProcessKeyValues(runtime, graph, tenant),
            session=session,
        )
    )


def one_shot_action_policies(
    session: Any, pool: Any, config: RuntimeConfig
) -> ActionPolicies:
    """The action policy of a one-shot command that runs as the process identity."""
    from arbora.api.invoke.bootstrap import (
        build_operation_runtime,
        build_service_claims,
    )
    from arbora.api.invoke.plan import PLAN_LEASE_KIND
    from arbora.epistemic import ClientContext
    from arbora.identity.ports import engine_identity_admin
    from arbora.mcp_server.served_invocation import (
        PoolLeases,
        PoolRuns,
    )

    graph = str(session.graph)

    def context(tenant: str) -> ClientContext:
        return ClientContext.from_actor(
            session.actor,
            tenant=tenant,
            audience=session.audience,
            scopes=session.scopes,
            policy_version=session.policy_version,
        )

    def as_process() -> Any:
        return pool.bind(context(session.tenant), graph)

    async def no_gate(_op_id: str, _tenant: str) -> None:
        # The command files no plan; an item that names one is not judged here.
        return None

    claims = build_service_claims(
        lambda: session.actor,
        audience=str(session.audience),
        policy_version=str(session.policy_version),
    )
    runtime = build_operation_runtime(
        pool=pool,
        graph=graph,
        connect_context=context,
        service_scopes=frozenset(session.scopes),
        service_principal=str(session.actor.actor_id),
        service_claims=claims,
    )
    authority = compose_approval_authority(
        admin=engine_identity_admin(graph),
        runtime=runtime,
        service_claims=claims,
        graph=graph,
        config=config,
    )
    leases = PoolLeases(as_process)
    policies = ActionPolicies()
    if authority is not None:
        approvals = Approvals(
            authority,
            leases=leases,
            plan_lease_kind=PLAN_LEASE_KIND,
            gate_reader=no_gate,
            expected=lambda tenant: ExpectedGrants.of(runtime, graph, tenant),
            runs=PoolRuns(pool, context),
        )
        bind_action_approvals(
            policies,
            approvals,
            leases=leases,
            session=lambda: session,
            runtime=runtime,
            graph=graph,
        )
    return policies
