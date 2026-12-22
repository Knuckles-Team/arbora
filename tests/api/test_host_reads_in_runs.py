"""Who reads the placement of the whole engine (ARBORA-OPS-R931.1)."""

from __future__ import annotations

import pytest
from test_invoke_contract import caller

from arbora.api.invoke.steps import principal_rule, refuse_host_read_in_run
from arbora.api.ops.registry_factory import get_registry
from arbora.api.registry import Effect, PrincipalRule
from arbora.security import run_tool_subset

pytestmark = pytest.mark.spec("ARBORA-OPS-R931.1")

PLACEMENT = ("CatalogList", "RebalancePlan")


def _placement_reads() -> list:
    return [op for op in get_registry() if op.id.rsplit(".", 1)[-1] in PLACEMENT]


def test_a_service_reads_the_placement_and_a_person_does_not() -> None:
    ops = _placement_reads()
    assert len(ops) == len(PLACEMENT)
    for op in ops:
        assert op.effect is Effect.READ
        assert op.principals is PrincipalRule.SERVICE_ONLY
        assert principal_rule(op, caller(principal_kind="service")) is None
        for kind in ("human", "agent"):
            assert principal_rule(op, caller(principal_kind=kind)) is not None


def test_an_agent_run_is_refused_under_a_service_identity_too() -> None:
    (op, *_rest) = _placement_reads()
    assert refuse_host_read_in_run(op, inside_run=False) is None
    refused = refuse_host_read_in_run(op, inside_run=True)
    assert refused is not None and refused.code == "PRINCIPAL_NOT_ALLOWED"
    ordinary = next(o for o in get_registry() if o.id == "query.uql")
    assert refuse_host_read_in_run(ordinary, inside_run=True) is None


def test_a_run_without_a_tool_list_still_counts_as_a_run() -> None:
    assert not run_tool_subset.inside_agent_run()
    with run_tool_subset.bind_run_tool_subset(()):
        assert run_tool_subset.inside_agent_run()
        assert run_tool_subset.run_tool_subset() == ()
    assert not run_tool_subset.inside_agent_run()


async def test_an_agent_behind_the_a2a_route_runs_inside_a_run() -> None:
    from arbora.modality.agent_input import MediaNormalizingAgent

    class Agent:
        async def run(self, _prompt: object, **_options: object) -> bool:
            return run_tool_subset.inside_agent_run()

    assert await MediaNormalizingAgent(Agent(), None).run("a question")
    assert not run_tool_subset.inside_agent_run()
