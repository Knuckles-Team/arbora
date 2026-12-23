"""A person who confirms a rollback or a scale reads what it changes (ARBORA-FLEET-R024.2).

The pipeline, the handlers and the approval check run; the engine's leases and the
connector are doubles. The connector declares nothing about its tools here, so arbora's own
plan is all that stands between the caller and the workload.
"""

from __future__ import annotations

from typing import Any

import pytest
from test_inner_calls import RULE, _Host, _shown
from test_invoke_contract import run

from arbora.mcp_server.served_invocation import _with_provisioning_ports
from tests.api._support import make_verified_caller
from tests.fleet.scaling.test_scaling_intent_reconciler import INTENT, intent
from tests.inventory import _declared

pytestmark = pytest.mark.spec("ARBORA-FLEET-R024.2", "ARBORA-OPS-R918.20")

SERVER = "container-manager-mcp"
RIGHTS = frozenset({"fleet:control", "mcp:delegate"})
ROLLBACK = "fleet.deploy_watch.dispatch"
SCALE = "fleet.reconcile.run"
DOWN = {"service": "shop/api", "probes": [{"status": "down", "detail": "503"}]}
UNDO = {"resource_type": "deployment", "name": "api", "namespace": "shop"}


class _Provisioning(_Host):
    """The host with the ports that act on workloads; a person asks."""

    def __init__(self, rules: dict[str, Any]) -> None:
        super().__init__(
            rules,
            people={"person:one": ("operator",)},
            fleet_declarations=_declared.declarations([SERVER]),
            **(_with_provisioning_ports({}) or {}),
        )

    def ask(self, op_id: str, params: dict[str, Any], **options: Any) -> Any:
        person = make_verified_caller("fleet:control")(
            principal="person:one", effective_scopes=RIGHTS
        )
        return run(
            self.services, op_id=op_id, params=params, supplied=person, **options
        )


def _scale(**target: Any) -> dict[str, Any]:
    record = intent(target={**INTENT["target"], **target})
    return {"intent": record.model_dump(mode="json"), "controller_id": "writer-1"}


def test_the_plan_of_a_rollback_names_the_workload_and_sends_that_one_call() -> None:
    host = _Provisioning({ROLLBACK: RULE})
    ref = host.planned(ROLLBACK, DOWN)
    shown = _shown(host, ref)
    assert (shown["calls.server"], shown["calls.tool"]) == (SERVER, "k8s_rollout_undo")
    assert shown["service"] == "shop/api"
    assert host.connector.sent == []
    host.approve(ref)
    assert host.confirm(ROLLBACK, DOWN, ref).code == "OK"
    assert host.connector.sent == [(SERVER, "k8s_rollout_undo", UNDO)]


@pytest.mark.parametrize("answer", [{"error": "denied"}, '{"error": "denied"}'])
def test_a_rollback_that_the_connector_refuses_is_not_reported_as_done(
    answer: Any,
) -> None:
    host = _Provisioning({ROLLBACK: RULE})
    host.connector.answer = answer
    ref = host.planned(ROLLBACK, DOWN)
    host.approve(ref)
    assert host.confirm(ROLLBACK, DOWN, ref).code == "UPSTREAM_FAILED"


def test_a_plan_for_one_workload_does_not_roll_back_another() -> None:
    host = _Provisioning({ROLLBACK: RULE})
    ref = host.planned(ROLLBACK, DOWN)
    host.approve(ref)
    other = {**DOWN, "service": "shop/billing"}
    assert host.confirm(ROLLBACK, other, ref).code == "PLAN_MISMATCH"
    assert host.connector.sent == []


@pytest.mark.parametrize(
    ("runtime", "tool"),
    [
        ("deployment", "k8s_scale_deployment"),
        ("statefulset", "k8s_scale_statefulset"),
    ],
)
def test_the_plan_of_a_scale_names_the_tool_and_the_workload(
    runtime: str, tool: str
) -> None:
    host = _Provisioning({SCALE: RULE})
    params = _scale(runtime_id=runtime, workload_id="shop/api")
    shown = _shown(host, host.planned(SCALE, params))
    assert (shown["calls.server"], shown["calls.tool"]) == (SERVER, tool)
    assert shown["intent.target.workload_id"] == "shop/api"
    assert shown["intent.desired_replicas"] == INTENT["desired_replicas"]
    assert host.connector.sent == []


def test_a_dry_run_and_an_unknown_runtime_plan_no_call() -> None:
    host = _Provisioning({SCALE: RULE})
    dry = {**_scale(runtime_id="deployment", workload_id="shop/api"), "dry_run": True}
    for params in (dry, _scale(runtime_id="unknown", workload_id="shop/api")):
        shown = _shown(host, host.planned(SCALE, params))
        assert "calls.server" not in shown
