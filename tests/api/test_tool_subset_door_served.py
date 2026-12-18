"""A run's call outside its tool subset is refused at the door (ARBORA-A2A-R002.2).

The run carries the subset the routing decision selected (the same carrier the
harness reads). Every tool call of the run reaches the one invoke pipeline, which
refuses a tool outside the subset with ``POLICY_DENIED`` (reason ``tool_not_allowed``)
before dispatch, whatever the harness checks.
"""

from __future__ import annotations

import pytest
from test_invoke_contract import operation, run, setup_services
from test_invoke_governance import fleet_decision

from arbora.api.ops.fleet import FleetCallParams
from tests.test_native_run_scope import scope


def _services():
    async def effect(op, params, supplied):
        return fleet_decision()

    services, runtime, *_ = setup_services(
        operation(id="fleet.call", params=FleetCallParams), fleet_effect=effect
    )

    async def answer() -> dict[str, int]:
        return {"value": 1}

    runtime.on_dispatch = answer
    return services, runtime


def _call(services, tool, salt="a"):
    return run(
        services,
        op_id="fleet.call",
        params={"server": "s", "tool": tool},
        idempotency_key=f"key:{tool}:{salt}",
    )


@pytest.mark.spec("ARBORA-A2A-R002.2")
def test_a_fleet_call_inside_the_run_subset_dispatches() -> None:
    services, runtime = _services()
    with scope(tool_subset=("graph_query",)):
        assert _call(services, "graph_query").code == "OK"
    assert len(runtime.calls) == 1


@pytest.mark.spec("ARBORA-A2A-R002.2")
def test_a_fleet_call_outside_the_run_subset_is_refused_before_dispatch() -> None:
    services, runtime = _services()
    with scope(tool_subset=("graph_query",)):
        refused = _call(services, "graph_search")
    assert refused.code == "POLICY_DENIED"
    assert refused.details == {"reason": "tool_not_allowed"}
    assert runtime.calls == []


@pytest.mark.spec("ARBORA-A2A-R002.2")
def test_a_run_with_no_subset_and_a_call_outside_any_run_are_unrestricted() -> None:
    services, runtime = _services()
    with scope(tool_subset=()):
        assert _call(services, "graph_search").code == "OK"
    assert _call(services, "graph_search", "b").code == "OK"
    assert len(runtime.calls) == 2
