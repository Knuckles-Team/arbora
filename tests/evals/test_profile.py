"""ARBORA-FLEET-R094.1: the model is a profile parameter; the endpoint is never written."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml

from arbora.evals.client import ChatModel, ModelStep, run_task, tool_definitions
from arbora.evals.profile import (
    SUITE_ROOT_PROFILES,
    EvalEndpointUnset,
    EvalProfileInvalid,
    load_profile,
    parse_profile,
    resolve_endpoint,
)
from tests.evals._support import ok, op_task

BASE: dict[str, Any] = {
    "name": "reference",
    "model_id": "small-local-moe",
    "endpoint_env": "EVAL_ENDPOINT",
    "api_key_env": "EVAL_KEY",
    "temperature": 0,
    "seed": 3,
    "max_output_tokens": 256,
    "max_turns": 6,
}


@pytest.mark.spec("ARBORA-FLEET-R094.1")
def test_profile_names_env_variables_not_endpoints_and_faults_are_typed(
    tmp_path: Path,
) -> None:
    reference = load_profile("reference")
    assert reference.temperature == 0 and reference.name == "reference"
    text = (SUITE_ROOT_PROFILES / "reference.yaml").read_text(encoding="utf-8")
    for forbidden in ("http", "://", "localhost", "127.0.0.1", "openai", "vllm"):
        assert forbidden not in text.lower()

    assert resolve_endpoint(reference, {reference.endpoint_env: " http://x "}) == (
        "http://x"
    )
    for env in ({}, {reference.endpoint_env: "  "}):
        with pytest.raises(EvalEndpointUnset) as unset:
            resolve_endpoint(reference, env)
        assert unset.value.code == "EVAL_ENDPOINT_UNSET"
        assert unset.value.variable == reference.endpoint_env

    cases = {
        "endpoint_env": {**BASE, "endpoint_env": "http://host:8000"},
        "model_id": {**BASE, "model_id": "see http://10.0.0.1/model"},
        "seed": {**BASE, "seed": -1},
        "max_turns": {**BASE, "max_turns": 0},
        "extra": {**BASE, "host": "somewhere"},
    }
    for field, document in cases.items():
        with pytest.raises(EvalProfileInvalid) as refused:
            parse_profile(document)
        assert refused.value.code == "EVAL_PROFILE_INVALID"
        assert field in refused.value.field or field == "extra"
    with pytest.raises(EvalProfileInvalid):
        parse_profile(["not", "a", "mapping"])

    folder = tmp_path / "profiles"
    folder.mkdir()
    (folder / "other.yaml").write_text(
        yaml.safe_dump({**BASE, "name": "different"}), encoding="utf-8"
    )
    with pytest.raises(EvalProfileInvalid) as renamed:
        load_profile("other", tmp_path)
    assert renamed.value.field == "name"


class _ScriptedModel:
    def __init__(self, steps: list[ModelStep]) -> None:
        self.steps = steps
        self.seen: list[list[dict[str, Any]]] = []

    async def step(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> ModelStep:
        assert [t["function"]["name"] for t in tools] == [
            "find",
            "ask",
            "why",
            "write",
            "act",
            "manage",
        ]
        self.seen.append(list(messages))
        return self.steps.pop(0)


class _Door:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def call(self, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        self.calls.append((tool, arguments))
        return ok({"value": 1})


@pytest.mark.spec("ARBORA-FLEET-R094.1")
def test_the_client_loop_exposes_six_tools_and_stops_at_max_turns() -> None:
    profile = parse_profile({**BASE, "max_turns": 3})
    task = op_task()
    model = _ScriptedModel(
        [
            ModelStep(tool="find", arguments={"intent": "read plan"}),
            ModelStep(
                tool="ask", arguments={"op": "memory.read", "params": {"key": "plan"}}
            ),
            ModelStep(text="The plan says go."),
        ]
    )
    door = _Door()
    done = asyncio.run(run_task(task, door, model, profile, "s" * 64))
    assert [c.tool for c in done.calls] == ["find", "ask"]
    assert done.final.answer == "The plan says go."
    assert door.calls[0] == ("find", {"intent": "read plan"})
    assert done.profile == "reference" and done.seed == 3

    endless = _ScriptedModel([ModelStep(tool="find", arguments={})] * 3)
    capped = asyncio.run(run_task(task, _Door(), endless, profile, "s" * 64))
    assert len(capped.calls) == 3 and capped.final.answer == ""
    assert len(tool_definitions()) == 6


@pytest.mark.spec("ARBORA-FLEET-R094.1")
def test_chat_model_posts_the_profile_and_reads_a_tool_call() -> None:
    seen: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append({"url": str(request.url), "body": json.loads(request.content)})
        message = {
            "content": "",
            "tool_calls": [
                {"function": {"name": "find", "arguments": '{"intent": "x"}'}}
            ],
        }
        return httpx.Response(200, json={"choices": [{"message": message}]})

    profile = parse_profile(BASE)
    model = ChatModel(
        "http://endpoint.invalid/v1/", "key", profile, httpx.MockTransport(handler)
    )
    step = asyncio.run(
        model.step([{"role": "user", "content": "hi"}], tool_definitions())
    )
    assert step.tool == "find" and step.arguments == {"intent": "x"}
    assert seen[0]["url"] == "http://endpoint.invalid/v1/chat/completions"
    assert seen[0]["body"]["model"] == "small-local-moe"
    assert seen[0]["body"]["seed"] == 3 and seen[0]["body"]["temperature"] == 0
