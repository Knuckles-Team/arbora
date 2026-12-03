"""ARBORA-FLEET-R093.3: tasks run only against the no-auth sandbox with fixture connectors."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from arbora.evals.client import ModelStep
from arbora.evals.profile import EvalError, parse_profile
from arbora.evals.run import EvalRun, run_suite
from arbora.evals.run_machine import RunState
from arbora.evals.target import EvalTargetNotSandbox, require_sandbox
from tests.evals._support import UNIVERSE, ok, op_task, suite_of

PROFILE = parse_profile(
    {
        "name": "reference",
        "model_id": "m",
        "endpoint_env": "E_ENDPOINT",
        "api_key_env": "E_KEY",
        "seed": 1,
        "max_output_tokens": 64,
        "max_turns": 2,
    }
)


class _Spy:
    def __init__(self) -> None:
        self.model_calls = 0
        self.door_calls = 0
        self.resets = 0

    async def step(self, messages: Any, tools: Any) -> ModelStep:
        self.model_calls += 1
        return ModelStep(text="done")

    async def call(self, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        self.door_calls += 1
        return ok({})

    async def reset(self) -> None:
        self.resets += 1


def _health(report: dict[str, Any]) -> Any:
    async def read() -> dict[str, Any]:
        return report

    return read


def _run(report: dict[str, Any], spy: _Spy, run: EvalRun) -> Any:
    return asyncio.run(
        run_suite(
            suite=suite_of(op_task("t-a"), op_task("t-b")),
            profile=PROFILE,
            health=_health(report),
            door=spy,
            model=spy,
            reset=spy.reset,
            universe=UNIVERSE,
            engine_version="1",
            run=run,
        )
    )


@pytest.mark.spec("ARBORA-FLEET-R093.3")
def test_a_non_sandbox_target_is_refused_before_any_model_call() -> None:
    for report in (
        {"mode": "production", "fleet": "live"},
        {"mode": "sandbox", "fleet": "live"},
        {},
    ):
        spy, run = _Spy(), EvalRun()
        with pytest.raises(EvalTargetNotSandbox) as refused:
            _run(report, spy, run)
        assert refused.value.code == "EVAL_TARGET_NOT_SANDBOX"
        assert isinstance(refused.value, EvalError)
        assert (spy.model_calls, spy.door_calls, spy.resets) == (0, 0, 0)
        assert run.state is RunState.FAILED
    assert "production" in str(refused.value) or "unknown" in str(refused.value)

    with pytest.raises(EvalTargetNotSandbox) as named:
        asyncio.run(require_sandbox(_health({"mode": "production", "fleet": "live"})))
    assert named.value.mode == "production"


@pytest.mark.spec("ARBORA-FLEET-R093.3")
def test_the_sandbox_resets_to_the_seed_state_before_each_task() -> None:
    spy, run = _Spy(), EvalRun()
    report = _run({"mode": "sandbox", "fleet": "fixture"}, spy, run)
    assert spy.resets == 2 and spy.model_calls == 2
    assert run.state is RunState.SCORED and report.state == "scored"
