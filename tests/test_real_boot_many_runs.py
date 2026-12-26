"""Many runs at the same time keep all places of the model busy, on the real engine.

The model of this test takes longer for an answer than any limit of a decision would call
quick, as a model that thinks does. That it takes long is no reason to ask it for less.
"""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

from tests import test_real_boot
from tests._boot_model import STEPS_TRIGGER
from tests.test_agents_start_real_engine import _message
from tests.test_real_boot import (
    BOOT_TIMEOUT_S,
    HEAVY_BOOT_TEST_TIMEOUT_S,
    _booted_stack,
)
from tests.test_real_boot_person_runs import EVERYDAY
from tests.test_real_boot_run_delegation import _send
from tests.test_real_boot_second_try import _agents_published

pytestmark = [
    pytest.mark.real_boot,
    pytest.mark.timeout(HEAVY_BOOT_TEST_TIMEOUT_S),
    pytest.mark.spec("ARBORA-CAPACITY-R752.9"),
]

RUNS, REQUESTS, SECONDS = 14, 3, 5
_PLACES = {name: RUNS + 1 for name in ("initial", "ceiling", "cell_ceiling")}


@contextmanager
def _stack(**named: float) -> Iterator[dict[str, Any]]:
    """The served stack over a model with a place for every run of these tests."""
    more = {"group": "boot", "min": 1, "group_slots": RUNS + 1, **named}
    capacity = {**_PLACES, **more}
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(test_real_boot, "MODEL_ENTRY", {"capacity": capacity})
        with _booted_stack(signer_grants=("tenant:boot",)) as booted:
            _agents_published(booted)
            yield booted


def _start(stack: dict[str, Any], who: str, requests: int, seconds: float) -> str:
    """One run that asks the model so often; the id by which its requests are found."""
    mark = uuid.uuid4().hex
    steps = json.dumps({"requests": requests, "seconds": seconds})
    ref = uuid.uuid4().hex
    token = stack["mint"](who, roles=EVERYDAY, session_ref=ref)
    asked = {
        "message": _message(f"{mark} {STEPS_TRIGGER} {steps}", {}),
        "blocking": False,
    }
    answer = _send(stack, token, "agents.run", asked)
    if answer.status_code == 428:  # a fresh engine asks before every write
        plan = answer.json()["error"]["details"]["plan_ref"]
        answer = _send(stack, token, "agents.run", asked, **{"Arbora-Plan-Ref": plan})
    assert answer.status_code == 200, f"{answer.text}\n{stack['logs']()[-6000:]}"
    return mark


def _times(stack: dict[str, Any], marks: list[str]) -> list[dict[str, Any]]:
    path = Path(f"{stack['model_requests']}.times")
    rows = map(json.loads, path.read_text().splitlines() if path.exists() else ())
    return [row for row in rows if any(mark in row["user"] for mark in marks)]


def _all_times(
    stack: dict[str, Any], marks: list[str], requests: int = REQUESTS
) -> list[dict[str, Any]]:
    until = time.monotonic() + BOOT_TIMEOUT_S
    while len(rows := _times(stack, marks)) < requests * len(marks):
        assert time.monotonic() < until, f"{rows}\n{stack['logs']()[-6000:]}"
        time.sleep(0.5)
    return rows


def _seconds(rows: list[dict[str, Any]]) -> float:
    return max(row["ended"] for row in rows) - min(row["began"] for row in rows)


def _seconds_of(stack: dict[str, Any], people: tuple[str, ...]) -> float:
    """How long the model worked on the runs of ``people`` that started together."""
    who = [people[number % len(people)] for number in range(RUNS)]
    with ThreadPoolExecutor(RUNS) as all_at_once:
        marks = list(
            all_at_once.map(lambda name: _start(stack, name, REQUESTS, SECONDS), who)
        )
    return _seconds(_all_times(stack, marks))


def test_the_runs_do_not_wait_for_each_other() -> None:
    with _stack() as stack:
        slow = _start(stack, "ada", 1, 10 * SECONDS)
        took = {
            people: _seconds_of(stack, people) for people in (("ada",), ("ada", "bea"))
        }
        print("SECONDS", took, "slow run", _times(stack, [slow]))
        # One after another each would take RUNS * REQUESTS * SECONDS.
        assert max(took.values()) < 3 * REQUESTS * SECONDS, took


def _limit(stack: dict[str, Any]) -> int:
    """The places of the model as an operator reads them."""
    token = stack["mint"]("root", roles=(*EVERYDAY, "work:read"), ttl=300)
    read = _send(stack, token, "capacity.agents.running", {})
    assert read.status_code == 200, read.text
    [row] = read.json()["result"]["value"]["model_limits"]
    return int(row["limit"])


def test_places_that_slow_answers_took_come_back() -> None:
    with _stack(slow_after_seconds=2) as stack:
        for _ in range(3):
            _all_times(stack, [_start(stack, "ada", 1, 4)], 1)
        _all_times(stack, [_start(stack, "ada", 1, 0)], 1)
        assert _limit(stack) < 3
        _all_times(stack, [_start(stack, "ada", RUNS + 1, 0)], RUNS + 1)
        assert _limit(stack) == RUNS + 1
