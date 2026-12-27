"""The bounds of a run come from the operator (ARBORA-CAPACITY-R752.7)."""

from __future__ import annotations

import dataclasses
import json
from typing import Any

import pytest
from meristem.graph import RunRequest

from arbora.a2a.run_worker import _TEXT
from arbora.agent_runs import decide_run
from arbora.api.errors import _DETAIL_PROJECTORS, ArboraErrorCode
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops.plan_execution import _require_steps, run_plan_for
from arbora.core.run_bounds import (
    NO_BOUND,
    ProgramLimits,
    RunBounds,
    lower,
    said_at_the_start,
    within_bounds,
)
from arbora.core.run_end import RunEnd
from arbora.core.settings import ArboraConfig, RuntimeConfig

pytestmark = pytest.mark.spec("ARBORA-CAPACITY-R752.7")


def _config(monkeypatch: pytest.MonkeyPatch, **bounds: Any) -> RuntimeConfig:
    model = {"id": "m", "base_url": "http://x/v1"}
    monkeypatch.setenv("CHAT_MODELS", json.dumps([model]))
    monkeypatch.setenv("ARBORA_RUN_BOUNDS", json.dumps(bounds))
    return RuntimeConfig()


def _decided(config: RuntimeConfig, max_steps: int | None = None) -> Any:
    request = RunRequest(task="a question", run_id="run-1", max_steps=max_steps)
    return decide_run(request, config=config)


def test_the_start_names_each_bound_that_is_not_there() -> None:
    limits = "tokens, tool_calls, open_seconds, steps"
    assert limits in said_at_the_start(RunBounds())
    every = RunBounds(tokens=1, tool_calls=1, open_seconds=1.0, steps=1)
    assert "no limit for: nothing" in said_at_the_start(every)
    assert "for: requests, " in said_at_the_start(RunBounds(requests=None))


def test_a_plan_has_no_fixed_number_of_steps(monkeypatch: pytest.MonkeyPatch) -> None:
    plan: dict[str, Any] = {"tasks": [{}] * 5_000}
    _require_steps(plan, _config(monkeypatch))
    with pytest.raises(OperationRefused) as refused:
        _require_steps(plan, _config(monkeypatch, steps=100))
    told = _DETAIL_PROJECTORS[ArboraErrorCode(refused.value.code)](
        refused.value.details
    )
    assert "the operator allows 100" in told["reason"]
    assert "raises steps in ARBORA_RUN_BOUNDS" in told["reason"]
    _require_steps({"tasks": [{}] * 100}, _config(monkeypatch, steps=100))


@pytest.mark.parametrize(
    ("bounds", "field", "value"),
    [
        ({}, "request_limit", 50),
        ({"requests": 400}, "request_limit", 400),
        ({"requests": None}, "request_limit", None),
        ({"tokens": 10}, "total_tokens_limit", 10),
        ({}, "tool_calls_limit", NO_BOUND),
        ({"tool_calls": 7}, "tool_calls_limit", 7),
        ({"seconds": 30.0}, "timeout_seconds", 30.0),
        ({"open_seconds": 60.0}, "max_open_seconds", 60.0),
    ],
)
def test_each_bound_reaches_the_run(
    monkeypatch: pytest.MonkeyPatch,
    bounds: dict[str, Any],
    field: str,
    value: Any,
) -> None:
    budget = _decided(_config(monkeypatch, **bounds)).budget
    assert getattr(budget, field) == value


@pytest.mark.parametrize(
    ("asked", "allowed", "most"),
    [(None, None, NO_BOUND), (9_000, None, 9_000), (9_000, 40, 40), (3, 40, 3)],
)
def test_a_run_may_only_ask_for_less(
    monkeypatch: pytest.MonkeyPatch,
    asked: int | None,
    allowed: int | None,
    most: int,
) -> None:
    config = _config(monkeypatch, steps=allowed)
    assert _decided(config, asked).stop.max_steps == most


@pytest.mark.parametrize(
    "bounds",
    [{"steps": 0}, {"seconds": 0}, {"seconds": None}, {"requests": True}, {"new": 1}],
)
def test_a_wrong_bound_ends_the_start(
    bounds: dict[str, Any],
) -> None:
    with pytest.raises(ValueError):
        ArboraConfig(ARBORA_RUN_BOUNDS=bounds)


@pytest.mark.parametrize(
    ("end", "field"),
    [
        (RunEnd.REQUESTS_USED_UP, "requests"),
        (RunEnd.TOKENS_USED_UP, "tokens"),
        (RunEnd.TOOL_CALLS_USED_UP, "tool_calls"),
        (RunEnd.TIME_USED_UP, "seconds"),
        (RunEnd.OPEN_TOO_LONG, "open_seconds"),
        (RunEnd.PLAN_TOO_LONG, "steps"),
    ],
)
def test_the_person_reads_which_bound_can_be_raised(end: RunEnd, field: str) -> None:
    assert field in RunBounds.model_fields
    assert f"raises {field} in ARBORA_RUN_BOUNDS" in _TEXT[end]


def test_the_lowest_limit_that_is_set_counts() -> None:
    assert (lower(None, 3, 2), lower(None)) == (2, None)


@pytest.mark.spec("ARBORA-PTE-R004.1")
@pytest.mark.parametrize("way", ["a run", "a plan"])
def test_each_bound_of_a_program_comes_from_the_operator(
    monkeypatch: pytest.MonkeyPatch, way: str
) -> None:
    limits = {
        "seconds": 3.5,
        "memory_mb": 32,
        "calls": 41,
        "changes": 4,
        "run_reads": 42,
        "run_changes": 43,
        "printed_chars": 44,
        "faults": 5,
        "layers": ["filter"],
        "wait_seconds": 6.5,
        "waiting": 7,
        "questions": 8,
    }
    # A bound that is added later has to be set here too.
    assert limits.keys() == ProgramLimits.model_fields.keys()
    config = _config(monkeypatch, program=limits)
    if way == "a run":
        plan = _decided(config)
    else:
        task = {"task_id": "a", "prompt": "a question", "depends_on": []}
        plan = {"tasks": [task], "output_task_id": "a", "plan_digest": "d"}
        plan |= {"max_concurrency": 1, "max_steps": 1}
        plan = within_bounds(run_plan_for(plan, "m"), config)
    # Arbora itself counts what a run asks of its person (ARBORA-PTE-R005.1, R005.2).
    assert (limits.pop("wait_seconds"), limits.pop("waiting")) == (6.5, 7)
    assert limits.pop("questions") == 8
    program = dataclasses.asdict(plan.harness.program)
    assert program.pop("memory_bytes") == 32 * 1024 * 1024
    assert program | {"memory_mb": 32} == limits | {"layers": ("filter",)}
