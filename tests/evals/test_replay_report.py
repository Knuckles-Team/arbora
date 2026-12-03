"""ARBORA-FLEET-R094.3: a recorded transcript replays to a byte-identical report."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from arbora.evals.client import ModelStep
from arbora.evals.profile import parse_profile
from arbora.evals.replay import EvalTranscriptStale, replay_report
from arbora.evals.report import dump_report
from arbora.evals.run import run_suite
from tests.evals._support import UNIVERSE, ok, op_task, suite_of

PROFILE = parse_profile(
    {
        "name": "reference",
        "model_id": "m",
        "endpoint_env": "E_ENDPOINT",
        "api_key_env": "E_KEY",
        "seed": 1,
        "max_output_tokens": 64,
        "max_turns": 4,
    }
)


class _Client:
    """A model and a door in one: asks for the stored note, then answers."""

    def __init__(self) -> None:
        self.turn = 0

    async def step(self, messages: Any, tools: Any) -> ModelStep:
        self.turn += 1
        if self.turn % 2 == 1:
            return ModelStep(
                tool="ask",
                arguments={"op": "memory.read", "params": {"key": "plan"}},
            )
        return ModelStep(text="It says go.")

    async def call(self, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        return ok({"value": {"key": arguments["params"]["key"], "z": 1, "a": 2}})

    async def reset(self) -> None:
        return None


async def _health() -> dict[str, Any]:
    return {"mode": "sandbox", "fleet": "fixture"}


def _suite() -> Any:
    return suite_of(
        op_task("t-a", params_match={"key": "plan"}),
        op_task("t-b", op="decision.list", family="decision.list"),
    )


def _run(record: Path) -> Any:
    client = _Client()
    return asyncio.run(
        run_suite(
            suite=_suite(),
            profile=PROFILE,
            health=_health,
            door=client,
            model=client,
            reset=client.reset,
            universe=UNIVERSE,
            engine_version="0.1.0",
            record_dir=record,
        )
    )


@pytest.mark.spec("ARBORA-FLEET-R094.3")
def test_replay_is_byte_identical_and_a_stale_suite_is_refused(tmp_path: Path) -> None:
    record = tmp_path / "rec"
    live = _run(record)
    assert sorted(p.name for p in record.glob("*.jsonl")) == ["t-a.jsonl", "t-b.jsonl"]
    replayed = replay_report(record, _suite(), UNIVERSE, engine_version="0.1.0")
    assert dump_report(replayed) == dump_report(live)
    assert dump_report(
        replay_report(record, _suite(), UNIVERSE, engine_version="0.1.0")
    ) == (dump_report(live))
    assert live.overall.tasks == 2 and live.overall.first_try == 1
    assert "timestamp" not in dump_report(live)

    stale = suite_of(op_task("t-a", params_match={"key": "other"}), op_task("t-b"))
    with pytest.raises(EvalTranscriptStale) as refused:
        replay_report(record, stale, UNIVERSE, engine_version="0.1.0")
    assert refused.value.code == "EVAL_TRANSCRIPT_STALE"
    assert refused.value.recorded == _suite().digest
    assert refused.value.current == stale.digest
