"""Per-model concurrency applies the engine decision (ARBORA-CAPACITY-R752)."""

from __future__ import annotations

import json
from typing import Any

import pytest

from arbora.api.domain.fleet.throttle_service import (
    FALLBACK_MODEL_LIMIT,
    ModelCapacityGate,
)
from arbora.fleet.capacity_binding import model_capacity_ask, with_capacity

ANSWER = {
    "limit": 6,
    "effective_limit": 3,
    "breaker": "half_open",
    "granted": 2,
    "group_slots_free": 1,
}
PIN = {
    "component_id": "capacity",
    "kind": "feature_schema",
    "definition_digest": "sha256:" + "0" * 64,
}


def _record(option: str) -> dict[str, Any]:
    return {
        "records": [
            {"outcome": {"outcome": "advisory", "scores": [{"option_id": option}]}}
        ]
    }


@pytest.mark.spec("ARBORA-CAPACITY-R752")
async def test_limit_comes_from_engine_decision() -> None:
    asked: list[dict[str, Any]] = []

    async def decide(request: dict[str, Any]) -> Any:
        asked.append(request)
        return _record("capacity:" + json.dumps(ANSWER))

    async def observations(endpoint: str):
        return [{"at_ms": 1, "latency_ms": 900, "outcome": "success"}], {"group": "gpu"}

    gate = ModelCapacityGate(
        model_capacity_ask(decide, observations, tenant="t1", feature_schema=PIN)
    )
    answered = await gate.limit_for("model-a")
    assert (answered.limit, answered.breaker, answered.group_slots) == (
        3,
        "half_open",
        2,
    )
    (request,) = asked
    assert request["question"]["kind"] == "model_capacity"
    names = {p["name"] for p in request["params"]}
    assert names == {"capacity_observations", "capacity_bounds"}


@pytest.mark.spec("ARBORA-CAPACITY-R752")
async def test_no_decision_a_failed_ask_or_a_malformed_answer_fall_back_to_one() -> (
    None
):
    async def nothing(endpoint: str):
        return None

    async def broken(endpoint: str):
        raise RuntimeError("engine down")

    async def malformed(endpoint: str):
        return {"effective_limit": "many", "breaker": "ajar", "granted": 1}

    for ask in (nothing, broken, malformed):
        answered = await ModelCapacityGate(ask).limit_for("model-a")
        assert answered.limit == FALLBACK_MODEL_LIMIT == 1
        assert answered.breaker == "closed"


@pytest.mark.spec("ARBORA-CAPACITY-R752")
async def test_the_composition_binds_a_gate_that_falls_back_until_an_ask_is_bound() -> (
    None
):
    async def send(method: str, params: dict[str, Any], tenant: str) -> Any:
        raise AssertionError("no engine call before a window closes")

    bound, _ = with_capacity({}, send)
    assert (await bound["model_capacity_gate"].limit_for("m")).limit == 1

    async def ask(endpoint: str):
        return ANSWER

    bound, _ = with_capacity({"model_capacity_ask": ask}, send)
    assert (await bound["model_capacity_gate"].limit_for("m")).limit == 3
    assert {"throttle_registry", "outcome_recorder", "partition_limiter"} <= set(bound)


# --- The inference gateway applies the engine limit (the slot of every model request) ---


class _Gate:
    """A gate whose engine answer the test changes between acquires."""

    def __init__(self, answer):
        self.answer = answer
        self.asked: list[str] = []

    async def limit_for(self, endpoint: str):
        from arbora.api.domain.fleet.throttle_service import ModelCapacity

        self.asked.append(endpoint)
        return ModelCapacity(*self.answer)


async def _peak(slots, endpoint: str, callers: int) -> int:
    import asyncio

    live = peak = 0

    async def one() -> None:
        nonlocal live, peak
        async with slots.slot(endpoint):
            live += 1
            peak = max(peak, live)
            await asyncio.sleep(0.01)
            live -= 1

    await asyncio.gather(*(one() for _ in range(callers)))
    return peak


@pytest.mark.spec("ARBORA-CAPACITY-R752")
async def test_the_gateway_runs_an_endpoint_within_the_engine_limit() -> None:
    from arbora.fleet.model_slots import ModelObservations, ModelSlots

    gate: Any = _Gate((3, "closed", 2))  # the group grants two of the three
    observations = ModelObservations()
    slots = ModelSlots(gate, observations)
    assert await _peak(slots, "model-a", 6) == 2
    assert set(gate.asked) == {"model-a"}
    gate.answer = (
        4,
        "closed",
        4,
    )  # the engine raised the limit: the next acquires follow
    assert await _peak(slots, "model-a", 6) == 4
    rows = observations.recorded("model-a")
    assert len(rows) == 12 and {r["outcome"] for r in rows} == {"success"}


@pytest.mark.spec("ARBORA-CAPACITY-R752")
async def test_an_open_breaker_refuses_and_a_failed_call_is_recorded() -> None:
    from arbora.api.domain.fleet.throttle_service import CapacityThrottled
    from arbora.fleet.model_slots import ModelObservations, ModelSlots

    gate: Any = _Gate((0, "open", 0))
    observations = ModelObservations()
    slots = ModelSlots(gate, observations)
    with pytest.raises(CapacityThrottled):
        async with slots.slot("model-a"):
            raise AssertionError("an open endpoint admits nothing")
    gate.answer = (1, "closed", 1)
    with pytest.raises(RuntimeError):
        async with slots.slot("model-a"):
            raise RuntimeError("upstream failed")
    assert [r["outcome"] for r in observations.recorded("model-a")] == ["failure"]


@pytest.mark.spec("ARBORA-CAPACITY-R752")
async def test_the_composition_binds_slots_over_the_engine_ask_and_the_fallback_is_one() -> (
    None
):
    async def send(method: str, params: dict[str, Any], tenant: str) -> Any:
        raise AssertionError("no engine call here")

    bound, _ = with_capacity({}, send)  # no ask bound: the fallback of one
    assert await _peak(bound["model_slots"], "m", 4) == 1

    async def ask(endpoint: str):
        return {**ANSWER, "effective_limit": 3, "granted": 3}

    bound, _ = with_capacity({"model_capacity_ask": ask}, send)
    assert await _peak(bound["model_slots"], "m", 6) == 3


@pytest.mark.spec("ARBORA-CAPACITY-R752")
def test_an_endpoint_without_declared_bounds_asks_no_engine() -> None:
    from arbora.fleet.model_slots import declared_bounds

    with pytest.raises(LookupError):
        declared_bounds({"base_url": "http://x"}, now_ms=1)
    declared = {
        "group": "gpu",
        "initial": 2,
        "min": 1,
        "ceiling": 8,
        "cell_ceiling": 16,
        "group_slots": 4,
    }
    assert declared_bounds({"capacity": declared}, now_ms=7) == {
        **declared,
        "now_ms": 7,
    }


@pytest.mark.spec("ARBORA-CAPACITY-R752")
async def test_the_host_models_port_gates_registry_endpoints_only() -> None:
    from pydantic_ai.messages import ModelRequest
    from pydantic_ai.models import ModelRequestParameters
    from pydantic_ai.models.test import TestModel

    from arbora.fleet.gated_model import GatedModel, gated_models
    from arbora.fleet.model_slots import ModelObservations, ModelSlots
    from arbora.mcp_server.harness_ports import _model_slots

    gate: Any = _Gate((1, "closed", 1))
    slots = ModelSlots(gate, ModelObservations())
    resolve = gated_models(
        lambda model_id: TestModel() if model_id == "ep" else model_id, slots
    )
    assert resolve("bare-id") == "bare-id"
    model = resolve("ep")
    assert isinstance(model, GatedModel)
    await model.request(
        [ModelRequest.user_text_prompt("hi")], None, ModelRequestParameters()
    )
    assert len(slots._observations.recorded("ep")) == 1

    from types import SimpleNamespace

    served = SimpleNamespace(runtime=SimpleNamespace(bindings={"model_slots": slots}))
    assert _model_slots(served) is slots and _model_slots(None) is None


@pytest.mark.spec("ARBORA-CAPACITY-R752")
def test_an_endpoint_without_declared_capacity_warns_once_at_start(caplog) -> None:
    import logging

    from arbora.fleet.model_slots import warn_undeclared_endpoints

    declared = {
        k: 1 for k in ("initial", "min", "ceiling", "cell_ceiling", "group_slots")
    } | {"group": "g"}
    entries: dict[str, dict[str, Any]] = {
        "a": {"capacity": declared},
        "b": {},
        "c": {"base_url": "x"},
    }
    with caplog.at_level(logging.WARNING):
        assert warn_undeclared_endpoints(entries) == ["b", "c"]
    messages = [
        r.getMessage()
        for r in caplog.records
        if "declares no capacity" in r.getMessage()
    ]
    assert len(messages) == 2 and "b" in messages[0] and "c" in messages[1]


@pytest.mark.spec("ARBORA-CAPACITY-R752")
def test_the_registry_carries_the_declared_capacity_of_an_endpoint(monkeypatch) -> None:
    import json

    from arbora.core.model_registry import model_entries
    from arbora.core.settings import RuntimeConfig

    capacity = {"group": "g", "initial": 2}
    monkeypatch.setenv(
        "CHAT_MODELS",
        json.dumps([{"id": "m", "base_url": "http://x/v1", "capacity": capacity}]),
    )
    config = RuntimeConfig()
    assert model_entries(config)["m"]["capacity"] == capacity
