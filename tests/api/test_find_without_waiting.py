"""A search holds up nobody, and says of an operation what it said before."""

from __future__ import annotations

import asyncio
import gc
import subprocess
import sys
import threading
import time
from functools import cache
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.mcp.discovery import describe_op, find_visible, op_facts
from arbora.api.mcp.op_facts import OpFacts
from arbora.api.mcp.resolve import IntentResolver
from arbora.api.ops.registry_factory import get_registry

pytestmark = pytest.mark.spec("ARBORA-HOST-R053.1")

#: The five operations whose parameters hold every other operation of the engine.
_LARGEST = "apply change envelope drafts branch write"
#: The longest time in which nothing else is served, in seconds.
_HELD_S = 0.25


class _Everything:
    async def visible(self, resources: list[Any], _caller: Any) -> list[bool]:
        return [True] * len(resources)


@cache
def _registry() -> Any:
    return get_registry()


async def _find(intent: str, facts: OpFacts | None = None) -> dict[str, Any]:
    return await find_visible(
        registry=_registry(),
        caller=SimpleNamespace(),
        policy_gate=_Everything(),
        resolver=IntentResolver(),
        fleet_search=None,
        budget_s=5.0,
        intent=intent,
        facts=facts,
    )


async def _longest_silence(work: Any) -> float:
    """The longest time in which the loop served nothing but ``work``."""
    longest, last = 0.0, time.perf_counter()
    task = asyncio.ensure_future(work)
    while not task.done():
        await asyncio.sleep(0.002)
        now = time.perf_counter()
        longest, last = max(longest, now - last), now
    task.result()
    return longest


def test_a_search_over_all_operations_holds_up_nobody() -> None:
    registry = _registry()
    facts = op_facts(registry)
    facts.learn()

    # The server never searches its modules for garbage again (ARBORA-HOST-R046).
    gc.freeze()

    async def silences() -> list[float]:
        asked = ("list the graphs", _LARGEST, _LARGEST)
        return [await _longest_silence(_find(each, facts)) for each in asked]

    try:
        held = asyncio.run(silences())
    finally:
        gc.unfreeze()
    assert max(held) < _HELD_S, held


def test_a_search_answers_with_the_full_description_of_each_operation() -> None:
    found = asyncio.run(_find("read the nodes of a graph by their label"))["items"]
    assert found
    registry = _registry()
    assert found == [describe_op(registry[item["op"]]) for item in found]


def _op(name: str) -> Any:
    return SimpleNamespace(id=name)


def test_an_operation_is_described_once_for_all_who_ask() -> None:
    made: list[str] = []
    both_wait = threading.Barrier(2, timeout=10)

    def describe(op: Any) -> dict[str, Any]:
        made.append(op.id)
        if op.id == "first":
            both_wait.wait()
        return {"op": op.id}

    facts = OpFacts((), describe=describe, schema=lambda _model: {})

    async def two() -> list[Any]:
        # The second one asks while the first one still builds.
        first = asyncio.create_task(facts.described([_op("first")]))
        while not made:
            await asyncio.sleep(0.001)
        second = asyncio.create_task(facts.described([_op("first"), _op("next")]))
        await asyncio.sleep(0.05)
        await asyncio.to_thread(both_wait.wait)
        return [await first, await second, await facts.described([_op("next")])]

    first, second, third = asyncio.run(two())
    assert sorted(made) == ["first", "next"]
    assert (first, third) == ([{"op": "first"}], [{"op": "next"}])
    assert second == [{"op": "first"}, {"op": "next"}]


def test_a_changed_answer_changes_no_later_one() -> None:
    facts = op_facts(_registry())

    async def twice() -> tuple[Any, Any]:
        [first] = (await _find("list the graphs", facts))["items"][:1]
        first["summary"] = "changed by whoever sent it on"
        return first["op"], (await _find("list the graphs", facts))["items"][0]

    name, again = asyncio.run(twice())
    assert again == describe_op(_registry()[name])


_FRESH = """
import json, os, sys
os.environ["OWN_KEY"] = "for-this-test"
entry = {"id": "own", "base_url": "http://127.0.0.1:9/v1", "api_key_env": "OWN_KEY"}
os.environ["CHAT_MODELS"] = json.dumps([entry])
from arbora.agent_runs import _endpoint_model, load_model_library
from arbora.core.settings import RuntimeConfig
config = RuntimeConfig()
load_model_library(config)
before = set(sys.modules)
_endpoint_model("own", config)
print(sorted(set(sys.modules) - before))
"""


@pytest.mark.spec("ARBORA-HOST-R053.2")
def test_the_first_model_request_imports_nothing_more() -> None:
    ran = subprocess.run(
        [sys.executable, "-c", _FRESH], capture_output=True, text=True, timeout=120
    )
    assert ran.returncode == 0, ran.stderr
    assert ran.stdout.strip().splitlines()[-1] == "[]"


@pytest.mark.spec("ARBORA-HOST-R053.2")
def test_a_start_waits_for_its_libraries_and_survives_one_that_fails() -> None:
    from arbora.mcp_server.host_start import beside_the_start

    loaded: list[str] = []

    def load() -> None:
        time.sleep(0.1)
        loaded.append("there")

    def fails() -> None:
        raise ImportError("this library is not installed")

    beside_the_start(load)()
    beside_the_start(fails)()
    assert loaded == ["there"]
