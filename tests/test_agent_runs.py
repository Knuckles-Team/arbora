"""Agent runs execute through the harness run loop with the Arbora providers bound."""

from __future__ import annotations

import json
from functools import partial
from pathlib import Path
from typing import Any

import pytest
from meristem.host_ports import HostPorts
from pydantic_ai.models.test import TestModel

from arbora import agent_runs
from arbora.api.contracts.agent_control_contracts import AgentExecutionRequest
from arbora.api.domain.agent_host.host_port_adapters import (
    HostPortsSlot,
)
from arbora.core.settings import RuntimeConfig
from arbora.current_plan_publication import publication_scope
from arbora.run_origin import RunOriginRegistry
from arbora.security.session import use_session
from tests._checked_agent import checked_agent
from tests._eg_fakes import service_session
from tests._model_door import bare_model
from tests._support import run_events


class _Engine:
    def __init__(self) -> None:
        self.batches: list[list[dict[str, Any]]] = []

    def batch_typed_mutations(self, mutations: list[dict[str, Any]]) -> bool:
        self.batches.append(mutations)
        return True


def _model(model_id: str) -> Any:
    """The registry model; the bare ``test`` id answers once, without the plan tool."""
    if model_id == "test":
        return TestModel(call_tools=[])
    return agent_runs.resolve_model(model_id, config=RuntimeConfig(), door=bare_model)


async def _run(ports: HostPortsSlot) -> Any:
    """One run of the checked agent ``helper``, which has no tools."""
    session = service_session("t", "graph")
    with (
        use_session(session),
        agent_runs.native_run_scope(
            run_id="run",
            task_id="task",
            context_id="context",
            work_item_id="item",
            session=session,
            claim={
                "claimed": True,
                "tenant": "t",
                "lease_holder_ref": "w",
                "lease_epoch": 1,
                "fencing_token": 1,
            },
            definition=checked_agent("helper", ()),
        ),
    ):
        return await agent_runs.AgentRunPort(
            origins=RunOriginRegistry(), ports=ports, config=RuntimeConfig()
        ).execute_agent(
            AgentExecutionRequest(
                agent_name="helper", task="say hello", run_id="run", allowed_tools=()
            ),
            session=session,
        )


def _ports(engine: _Engine | None) -> HostPortsSlot:
    """A host slot carrying the run decision, model and event providers."""
    slot = HostPortsSlot()
    slot.bind(
        HostPorts(
            decide=partial(agent_runs.decide_run, config=RuntimeConfig()),
            models=_model,
            events=run_events(engine),
            scaffold_publication=publication_scope,
        )
    )
    return slot


@pytest.fixture
def bound(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> _Engine:
    registry = tmp_path / "models.json"
    registry.write_text(json.dumps({"default": "test"}), encoding="utf-8")
    monkeypatch.setenv("MODEL_REGISTRY_PATH", str(registry))
    engine = _Engine()
    return engine


@pytest.mark.spec("ARBORA-HOST-R001.2.1")
@pytest.mark.asyncio
async def test_agent_run_executes_through_the_harness_with_bound_providers(
    bound: _Engine,
) -> None:
    result = await _run(_ports(bound))

    assert result.run_id and result.output
    terminal = json.loads(bound.batches[-1][0]["properties"]["payload"])
    assert result.usage == terminal["result"]["usage"]
    assert result.usage and result.usage["requests"] == 1
    kinds = [
        json.loads(batch[0]["properties"]["payload"])["type"] for batch in bound.batches
    ]
    assert kinds == ["run_started", "node_transition", "graph_complete"]
    assert {batch[0]["node_type"] for batch in bound.batches} == {"RunEvent"}


@pytest.mark.spec("ARBORA-HOST-R001.2.1")
def test_a_registry_endpoint_builds_an_openai_compatible_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    registry = tmp_path / "models.json"
    registry.write_text(
        json.dumps(
            {"models": {"local": {"base_url": "http://127.0.0.1:1/v1", "model": "m"}}}
        ),
        encoding="utf-8",
    )
    config = RuntimeConfig()
    config.model_registry_path = str(registry)

    assert (
        agent_runs.resolve_model("unlisted", config=config, door=bare_model)
        == "unlisted"
    )
    assert (
        agent_runs.resolve_model("local", config=config, door=bare_model).model_name
        == "m"
    )


@pytest.mark.spec("ARBORA-HOST-R001.2.1")
@pytest.mark.asyncio
async def test_a_run_without_a_model_fails_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("MODEL_REGISTRY_PATH", raising=False)
    with pytest.raises(RuntimeError, match="no model"):
        await _run(_ports(None))


@pytest.mark.spec("ARBORA-A2A-R001")
@pytest.mark.parametrize(
    "usage",
    [
        {"input_tokens": -1},
        {"requests": True},
        {"cost": 12},
        {"output_tokens": 1.5},
        {"input_tokens": 9_007_199_254_740_992},
    ],
)
def test_usage_contract_refuses_unmeasured_or_invalid_counts(usage: Any) -> None:
    from pydantic import ValidationError

    from arbora.api.contracts.agent_control_contracts import AgentExecutionResult

    with pytest.raises(ValidationError):
        AgentExecutionResult(run_id="run", output="ok", usage=usage)


@pytest.mark.spec("ARBORA-A2A-R001")
def test_missing_usage_is_not_a_zero_measurement() -> None:
    from arbora.api.contracts.agent_control_contracts import AgentExecutionResult

    assert AgentExecutionResult(run_id="run", output="ok").usage is None
