"""The tool subset rides the harness carrier or is refused (ARBORA-A2A-R002.2.1).

The harness enforces ``HarnessConfig.action_space['tool_subset']`` itself (a call outside
it refuses ``TOOL_NOT_ALLOWED`` before the tool runs). ``carrying_harness`` is a structural
double of that config. The plan and the durable route are the real ones.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

import pytest
from meristem.graph.state import RunRequest

from arbora import agent_runs
from arbora.a2a.tool_subset import (
    selected_tools_of,
    with_tool_subset,
)
from arbora.core.settings import RuntimeConfig
from tests.test_native_run_scope import SESSION, scope


@dataclass(frozen=True)
class CarryingHarness:
    """The harness ``main`` config: ``action_space`` carries the enforced subset."""

    response_format: str = "text"
    action_space: Mapping[str, Any] | None = field(default=None)


@pytest.fixture
def carrying_harness(monkeypatch: pytest.MonkeyPatch) -> None:
    import meristem.graph.state as state

    monkeypatch.setattr(state, "HarnessConfig", CarryingHarness)


@dataclass(frozen=True)
class Plan:
    harness: Any


@pytest.mark.spec("ARBORA-A2A-R002.2.1")
def test_the_plan_carries_the_selected_subset_in_the_harness_field(
    carrying_harness: None,
) -> None:
    plan = Plan(CarryingHarness(action_space={"keep": 1}))
    carried = with_tool_subset(plan, ("graph_query", "graph_search"))
    assert carried.harness.action_space == {
        "keep": 1,
        "tool_subset": ["graph_query", "graph_search"],
    }
    assert with_tool_subset(plan, ()) is plan  # no subset selected: unrestricted
    assert selected_tools_of(
        {"metadata": {"a2a_route": {"selectedTools": ["graph_query"]}}}
    ) == ("graph_query",)
    assert selected_tools_of({"metadata": {}}) == ()


@pytest.mark.spec("ARBORA-A2A-R002.2.1")
def test_the_native_run_plan_is_planned_with_the_subset_of_its_owner(
    carrying_harness: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        agent_runs, "run_config", lambda config: {"agent_model": "test"}
    )
    import meristem.graph as graph

    monkeypatch.setattr(
        graph,
        "default_run_plan",
        lambda request, config: Plan(CarryingHarness()),
    )
    from arbora.mcp_server.harness_ports import shaped_run_plan

    request = RunRequest(task="hello", run_id="run", metadata={"session": SESSION})
    with scope(tool_subset=("graph_query",)):
        plan = agent_runs.decide_run(
            request, config=RuntimeConfig(), shape_plan=shaped_run_plan
        )
    assert plan.harness.action_space == {"tool_subset": ["graph_query"]}
    with scope():
        unrestricted = agent_runs.decide_run(
            request, config=RuntimeConfig(), shape_plan=shaped_run_plan
        )
        assert unrestricted.harness.action_space is None


@pytest.mark.spec("ARBORA-A2A-R002.2.1")
def test_the_released_harness_refuses_a_tool_outside_the_carried_subset() -> None:
    """The real ``HarnessConfig`` carries the subset and the harness refuses outside it.

    No structural double: the plan holds the released ``HarnessConfig``, the carrier is
    set by ``with_tool_subset`` and the refusal is the harness's own
    ``check_tool_allowed`` over the carried list (the same list the run loop reads).
    """
    from meristem.graph.state import HarnessConfig
    from meristem.harness.harness_config import ConsumerRefused, check_tool_allowed

    carried = with_tool_subset(Plan(HarnessConfig()), ("graph_query",))
    subset = carried.harness.action_space["tool_subset"]
    check_tool_allowed("graph_query", subset)
    with pytest.raises(ConsumerRefused) as refused:
        check_tool_allowed("graph_search", subset)
    assert str(refused.value) == "TOOL_NOT_ALLOWED" or "TOOL_NOT_ALLOWED" in repr(
        refused.value
    )
