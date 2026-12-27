"""Every way in which a run can act asks first (ARBORA-OPS-R021.4.5.1.2.1)."""

from __future__ import annotations

import dataclasses
import inspect
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any

import pytest

from arbora import agent_runs
from arbora.a2a.run_worker import HeldClaim, RunWorker, RunWorkerRefused
from tests.a2a.test_operation_bridge import session

pytestmark = pytest.mark.spec("ARBORA-OPS-R021.4.5.1.2.1")
CALLER = session(frozenset({"kg:read", "kg:write"}))

#: What each port of the harness is for a run. A port that is new in the harness has no
#: entry here and turns the first test red until somebody decides what it is.
PORTS = {
    # Acts by itself; each has its own case below.
    "models": "asks",
    "native": "asks",
    "remote": "asks",
    "tool_client": "asks",
    "gate_runner": "asks",
    # Acts through operations of arbora as the run's person (``run_principal_call``).
    "decision": "operation",
    "engine_decision": "operation",
    "cycle": "operation",
    "summary_provider": "operation",
    "study_content": "operation",
    "technique_measure": "operation",
    "run_trace": "operation",
    "changeset_submitter": "operation",
    "confirm": "operation",
    # Starts the agent of a step, as a run of its own for the same person.
    "agent_steps": "asks",
    # Sends the approved call of a run that goes on, by the way of every served verb.
    "cut_off_calls": "asks",
    "more_changes": "asks",
    "call_effect": "reads",
    # The run's own record. The engine checks owner and fence of each write.
    "checkpoint_store": "record",
    "scaffold_publication": "record",
    "events": "record",
    # Reads, waits or lists.
    "decide": "reads",
    "fleet": "reads",
    "keepalive": "reads",
    "approval": "reads",
    "liveness_wait": "reads",
    "step_gate": "reads",
    "sandbox_processes": "reads",
    # Belongs to the harness cycle, which a person's run does not start.
    "probe": "cycle",
    # Arbora binds none of these.
    "credentials": "unbound",
    "identity": "unbound",
    "caller": "unbound",
    "active_child_input": "unbound",
    "run_checkpoints": "unbound",
    "media_resolver": "unbound",
    "tool_scope": "reads",
    "run_history": "reads",
    "ecosystem_brief": "reads",
    "ecosystem_look": "reads",
    # Data of this process, and its closed processes for programs.
    "alternatives": "reads",
    "program_workers": "reads",
    # Tells the watcher of the run; it stores nothing itself.
    "durable_run_events": "reads",
    "run_memory": "unbound",
}


def test_every_port_of_the_harness_is_known() -> None:
    from meristem.host_ports import HostPorts

    assert {field.name for field in dataclasses.fields(HostPorts)} == set(PORTS)


def test_a_port_that_arbora_does_not_bind_stays_unbound() -> None:
    from arbora.agent_host import host_port_composition
    from arbora.mcp_server import harness_ports

    source = "".join(map(inspect.getsource, (host_port_composition, harness_ports)))
    for name, kind in PORTS.items():
        assert (f'"{name}"' in source) is (kind != "unbound"), name


async def _never(*_args: Any, **_kwargs: Any) -> Any:
    raise AssertionError("the effect was reached")


def _owned() -> Any:
    run = agent_runs.NATIVE_RUN.get()
    assert run is not None
    return run.ownership


async def _model(slots: Any, resolved: Any) -> None:
    from arbora.fleet.gated_model import ModelDoor

    model = ModelDoor(slots, None, _owned)("m", resolved)
    await model.request([], None, None)


async def _model_without_slots() -> None:
    from pydantic_ai.models.test import TestModel

    await _model(None, TestModel())


async def _model_by_its_id() -> None:
    await _model(None, "test")


async def _streamed_model() -> None:
    from pydantic_ai.models.test import TestModel

    from arbora.fleet.gated_model import ModelDoor

    model = ModelDoor(None)("m", TestModel())
    async with model.request_stream([], None, None):
        await _never()


async def _served_verb() -> None:
    from arbora.mcp_server import runtime

    await runtime._call_native_intent("act", _never, "r", {})


async def _remote_tool() -> None:
    from arbora.core.settings import RuntimeConfig
    from arbora.fleet.client_toolsets import build_url_toolset

    toolset = build_url_toolset("http://127.0.0.1:9/mcp", config=RuntimeConfig())
    await toolset.process_tool_call(None, _never, "t", {})


async def _tool_client() -> None:
    from arbora.fleet.client_rules import ClientRules
    from arbora.fleet.client_toolsets import _HostToolClient

    client = SimpleNamespace(call_tool=_never)
    await _HostToolClient(client, ClientRules(())).call_tool("t")


async def _operation() -> None:
    from arbora.agent_host.host_port_composition import run_principal_call

    await run_principal_call(None)("fleet.call", {}, "r")


async def _staged_blob() -> None:
    from arbora.agent_host.changeset_seams import engine_blob_stager

    await engine_blob_stager(_never, lambda _run: "t")("r", b"x")


async def _sandbox() -> None:
    from arbora.agent_host.changeset_seams import production_changeset_seams
    from arbora.api.domain.agent_host.host_port_adapters import SandboxGateRunner

    seams = dataclasses.replace(
        production_changeset_seams(_never, _never, lambda _run: None),
        is_sandbox=lambda _backend: True,
    )
    workspace = SimpleNamespace(backend=SimpleNamespace(root="/"), act=_never)
    with pytest.raises(RunWorkerRefused):
        await SandboxGateRunner(seams).apply_edits(workspace, ())
    await SandboxGateRunner(seams).run_gate(workspace, "true")


async def _agent_of_a_step() -> None:
    from arbora.a2a.agent_steps import run_agent_step

    await run_agent_step(lambda: SimpleNamespace(dispatch=_never), SimpleNamespace())  # type: ignore[arg-type]


WAYS: list[Callable[[], Awaitable[None]]] = [
    _model_without_slots,
    _model_by_its_id,
    _streamed_model,
    _served_verb,
    _remote_tool,
    _tool_client,
    _operation,
    _staged_blob,
    _sandbox,
    _agent_of_a_step,
]


@asynccontextmanager
async def _a_persons_run(reason: str | None) -> AsyncIterator[None]:
    worker = RunWorker(
        None,
        graph="g",
        tenant=str(CALLER.tenant),
        submitter="bea",
        standing=lambda: reason,
    )
    worker._fence, worker._until = ("w", 1, 1), float("inf")
    claim = {
        "claimed": True,
        "tenant": CALLER.tenant,
        "lease_holder_ref": "w",
        "lease_epoch": 1,
        "fencing_token": 1,
    }
    with agent_runs.native_run_scope(
        run_id="r",
        task_id="t",
        context_id="c",
        work_item_id="i",
        session=CALLER,
        claim=HeldClaim(claim, worker),
    ):
        yield


@pytest.mark.parametrize("way", WAYS, ids=lambda way: way.__name__)
async def test_a_run_whose_person_may_not_go_on_reaches_nothing(
    way: Callable[[], Awaitable[None]],
) -> None:
    async with _a_persons_run("PERSON_DISABLED"):
        with pytest.raises(RunWorkerRefused, match="PERSON_DISABLED"):
            await way()


async def test_a_person_who_may_go_on_is_asked_about_and_passes() -> None:
    from arbora.mcp_server import runtime

    reached: list[str] = []

    async def verb() -> dict[str, Any]:
        reached.append("act")
        return {"ok": True}

    async with _a_persons_run(None):
        assert await runtime._call_native_intent("act", verb, "r", {}) == {"ok": True}
    assert reached == ["act"]


async def test_work_that_outlives_its_run_is_refused() -> None:
    import asyncio

    ended = asyncio.Event()

    async def late() -> None:
        await ended.wait()
        await agent_runs.require_run_effect()

    async with _a_persons_run(None):
        task = asyncio.create_task(late())
        await asyncio.sleep(0)
    ended.set()
    with pytest.raises(RuntimeError, match="native run scope is closed"):
        await task


async def test_a_call_outside_a_run_is_not_asked_about() -> None:
    await agent_runs.require_run_effect()


@pytest.mark.parametrize("own", ["mcp_url", "mcp_config", "mcp_toolsets"])
def test_a_run_brings_no_tool_server_of_its_own(own: str) -> None:
    """Such a server would be called with arbora's service credential."""
    from pydantic import ValidationError

    from arbora.api.contracts.agent_control_contracts import AgentExecutionRequest

    with pytest.raises(ValidationError, match=own):
        AgentExecutionRequest(agent_name="a", task="t", **{own: "http://127.0.0.1:9"})  # type: ignore[arg-type]
