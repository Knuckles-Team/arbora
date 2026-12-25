"""The host composition of the operation ports (ARBORA-HOST-R038.1).

Each port is a protocol declared by the operation layer; the subsystem that owns the work
implements it, and the host composes the one record that every handler reads from
``context.services``. A handler never imports the subsystem.
"""

from __future__ import annotations

from typing import Any

from arbora import agent_runs, current_plan_publication, work_items
from arbora.a2a.run_identity import A2ARunIdentity
from arbora.api.ops.ports import OperationPorts
from arbora.control_plane.admission.port import ControlPlaneAppAdmission
from arbora.fleet.acceptance_source import OnboardingAcceptance
from arbora.fleet.capacity_leases import EngineCapacityLeases
from arbora.fleet.gated_model import model_resolver
from arbora.fleet.running_agents import EngineRunningAgents

__all__ = ["build_operation_ports"]


class ServedRunSettings:
    """What a plan run reads of this host: its settings, its models and its run scope."""

    run_config = staticmethod(agent_runs.run_config)
    native_run_scope = staticmethod(agent_runs.native_run_scope)

    def resolve_model(self, model_id: str, /, *, context: Any) -> Any:
        """The model behind the one door of this host (ARBORA-CAPACITY-R752.2)."""
        services = context.services
        return model_resolver(services.get, services["config"])(model_id)


def build_operation_ports() -> OperationPorts:
    """The record of every port this host serves."""
    return OperationPorts(
        apps=ControlPlaneAppAdmission(),
        fleet_acceptance=OnboardingAcceptance(),
        run_identity=A2ARunIdentity(),
        work_items=work_items,
        run_settings=ServedRunSettings(),
        plan_publication=current_plan_publication,
        run_executors=agent_runs.AgentRunPort,
        capacity_leases=EngineCapacityLeases(),
        running_agents=EngineRunningAgents(),
    )
