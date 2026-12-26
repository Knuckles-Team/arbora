"""A guardrail rule that arbora does not enforce is not published through it."""

from __future__ import annotations

from typing import Any

import pytest

from arbora.api.invoke import bootstrap
from arbora.api.invoke.owned_namespaces import refuse_idle_rule
from arbora.api.invoke.pipeline import OperationRefused

pytestmark = pytest.mark.spec("ARBORA-OPS-R918.86")

RULE = {"rule_id": "r", "applies_to_class": "c", "source_generation": "1"}


def _component(step: str, kind: str) -> dict[str, Any]:
    return {"op": {"op": step, "request": {"entry": {"kind": kind}}}}


@pytest.mark.parametrize(
    ("method", "params"),
    [
        ("DecisionLog", {"op": {"op": "propose_rule", "rule": RULE}}),
        ("DecisionLog", {"op": {"op": "approve_rule", "rule_id": "r"}}),
        ("DecisionLog", {"op": {"op": "promote_rule", "rule": RULE}}),
        ("AgentComponent", _component("publish", "guardrail_rule")),
    ],
)
def test_a_rule_that_no_agent_obeys_is_not_published(
    method: str, params: dict[str, Any]
) -> None:
    with pytest.raises(OperationRefused) as refused:
        refuse_idle_rule(method, params)
    assert refused.value.code == "POLICY_DENIED"
    assert refused.value.details["reason"] == "rule_without_effect"
    assert "No agent obeys" in refused.value.details["next_step"]


@pytest.mark.parametrize(
    ("method", "params"),
    [
        ("DecisionLog", {"op": {"op": "revoke_rule", "rule_id": "r"}}),
        ("DecisionLog", {"op": {"op": "list"}}),
        ("AgentComponent", _component("publish", "skill")),
        ("AgentComponent", _component("search", "guardrail_rule")),
        ("KvGet", {"namespace": "n", "key": "k"}),
    ],
)
def test_reading_and_revoking_stay_open(method: str, params: dict[str, Any]) -> None:
    refuse_idle_rule(method, params)


async def test_the_served_way_to_the_engine_asks_first(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def graph(_context: Any) -> str:
        return "graph"

    monkeypatch.setattr(bootstrap, "caller_dispatch_graph", graph)
    monkeypatch.setattr(bootstrap, "_eg_method_id", lambda _binding: "DecisionLog")
    asked: Any = {"op": {"op": "promote_rule", "rule": RULE}}
    nothing: Any = None
    with pytest.raises(OperationRefused, match="POLICY_DENIED"):
        await bootstrap.dispatch_eg_method(nothing, asked, nothing)
