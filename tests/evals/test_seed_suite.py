"""The seed suite holds one task for each capability area (ARBORA-FLEET-R093.4)."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest

from arbora.api.ops.registry_factory import get_registry
from arbora.evals.client import Action, run_task
from arbora.evals.profile import load_profile
from arbora.evals.score import WRITE_TOOLS, Call, score_task
from arbora.evals.tasks import AREAS, OpCallExpect, load_suite

ROOT = Path(__file__).resolve().parents[2] / "evals" / "mcp-first-try"


class ScriptedOracle:
    """The model that knows each task's answer: find, preview, then the resubmit."""

    def __init__(self, registry: Any, expect: OpCallExpect) -> None:
        self.op = registry.get(expect.op)
        self.expect = expect
        self.plan = "arbora_plan:oracle"

    async def next_action(
        self, prompt: str, history: Sequence[Call], tools: Sequence[str]
    ) -> Action:
        verb = self.op.verb.value
        arguments = {"op": self.expect.op, "params": dict(self.expect.params_match)}
        if not history:
            return Action("find", {"intent": prompt})
        if verb in WRITE_TOOLS:
            if len(history) == 1:
                return Action(verb, arguments)
            if len(history) == 2:
                return Action(
                    verb, {**arguments, "plan_ref": self.plan, "execute": True}
                )
        elif len(history) == 1:
            return Action(verb, arguments)
        return Action(answer="done")


class ArboraCityDoor:
    """The door's plan rule: a write previews, then runs only with the issued plan."""

    async def call(self, tool: str, arguments: Mapping[str, Any]) -> Mapping[str, Any]:
        if tool in WRITE_TOOLS and not arguments.get("execute"):
            return {
                "code": "CONFIRMATION_REQUIRED",
                "details": {"plan_ref": "arbora_plan:oracle"},
            }
        if (
            arguments.get("execute")
            and arguments.get("plan_ref") != "arbora_plan:oracle"
        ):
            return {"code": "PLAN_MISMATCH"}
        return {"code": "OK"}


@pytest.mark.spec("ARBORA-FLEET-R093.4")
def test_every_area_has_a_task_that_passes_with_a_scripted_oracle_client() -> None:
    suite = load_suite(ROOT)
    registry = get_registry()
    known = {str(op.id) for op in registry}
    assert {task.area for task in suite.tasks} >= set(AREAS)
    profile = load_profile(ROOT)
    previewed = 0
    for task in suite.tasks:
        assert isinstance(task.expect, OpCallExpect)
        op = registry.get(task.expect.op)
        assert op is not None, task.id
        if isinstance(op.params, type) and hasattr(op.params, "model_fields"):
            assert set(task.expect.params_match) <= set(op.params.model_fields), task.id
        transcript, _outputs = asyncio.run(
            run_task(
                task, profile, ScriptedOracle(registry, task.expect), ArboraCityDoor()
            )
        )
        score = score_task(task, transcript, known)
        assert score.first_try, (task.id, score)
        assert score.calls <= task.budget
        previewed += op.verb.value in WRITE_TOOLS
    assert previewed >= 4
