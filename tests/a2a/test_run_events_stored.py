"""A run whose record changes beside it is stored whole, or says that it is not.

ARBORA-A2A-R001.2.4 and ARBORA-A2A-R001.2.5: a real event log and a real run; only the
engine's records and the model are fakes.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Callable
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from meristem.host_ports import HostPorts
from pydantic_ai.messages import ModelResponse, TextPart
from pydantic_ai.models.function import FunctionModel

from arbora import agent_runs
from arbora.a2a.authority import WorkItemA2AAuthority
from arbora.a2a.event_log import EVENT_NAMESPACE, EVENT_SEQ_KEY, A2AEventLog
from arbora.api.domain.agent_host.host_port_adapters import HostPortsSlot
from arbora.api.ops.agents import task_record
from arbora.core.settings import RuntimeConfig
from arbora.run_origin import RunOriginRegistry
from arbora.security.session import use_session
from tests.a2a._admitted import admitted_in
from tests.a2a.test_agent_steps import LEAD, Agents, _message
from tests.test_agents_run_end_to_end import FakeEngine, run_events, session

pytestmark = pytest.mark.real_agent_check

BESIDE = pytest.mark.spec("ARBORA-A2A-R001.2.4")
SAID = pytest.mark.spec("ARBORA-A2A-R001.2.5")
WHO = session(frozenset({"kg:read", "kg:write"}))
#: Each part is longer than one event of streamed text, so the run writes in its middle.
PARTS = ("The first part. " * 40, "The second part. " * 40)


@pytest.fixture
def host(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    registry = tmp_path / "models.json"
    registry.write_text(json.dumps({"default": "test"}), encoding="utf-8")
    monkeypatch.setenv("MODEL_REGISTRY_PATH", str(registry))
    monkeypatch.setattr("arbora.a2a.event_log._AGAIN_S", (0.0, 0.0, 0.0))
    engine, slot = FakeEngine(), HostPortsSlot()
    config, origins = RuntimeConfig(), RunOriginRegistry()
    log = A2AEventLog(lambda: engine, config=config)
    authority = WorkItemA2AAuthority(
        lambda: engine,
        origins=origins,
        ports=slot,
        executor=agent_runs.AgentRunPort(origins=origins, ports=slot, config=config),
        config=config,
        events=log,
        standing_reader=admitted_in("tenant:one"),
    )
    authority.agents = authority.runs._agents = Agents()

    async def whole(_messages: Any, _info: Any) -> ModelResponse:
        return ModelResponse(parts=[TextPart("".join(PARTS))])

    async def in_parts(_messages: Any, _info: Any) -> AsyncIterator[str]:
        for part in PARTS:
            yield part

    slot.bind(
        HostPorts(
            decide=partial(agent_runs.decide_run, config=config),
            models=lambda _name: FunctionModel(whole, stream_function=in_parts),
            events=run_events(engine),
        )
    )
    return SimpleNamespace(engine=engine, authority=authority, log=log)


async def _done(host: Any) -> tuple[Any, dict[str, Any], list[dict[str, Any]]]:
    """The task as its person reads it, its item and its events."""
    with use_session(WHO):
        task = await asyncio.wait_for(
            host.authority.dispatch(
                message=_message(), idempotency_key="k", decision=LEAD
            ),
            20,
        )
        [item] = host.engine.work_items.rows.values()
        return task, item, await host.log.read(item, 0)


def _at_event(host: Any, number: int, act: Callable[..., Any], *, last: int) -> None:
    """Do ``act`` at each write that moves the run to an event ``number`` to ``last``."""
    items = host.engine.work_items
    store = items.cas_metadata
    done: set[int] = set()

    def cas(**request: Any) -> Any:
        before = request["expected_metadata"].get(EVENT_SEQ_KEY, 0)
        to = request["set_metadata"].get(EVENT_SEQ_KEY, 0)
        if to == before or not number <= to <= last:
            return store(**request)
        return act(items.rows[request["work_item_id"]], partial(store, **request), done)

    items.cas_metadata = cas


def _changed_once(row: dict[str, Any], write: Callable[[], Any], done: Any) -> Any:
    """Another part of arbora writes to the record between its read and this write."""
    if not done:
        done.add(1)
        row["metadata"] = {**row["metadata"], "note": "by another part of arbora"}
    return write()


def _no_store(*_asked: Any) -> Any:
    raise ConnectionError("the store of the events is away")


@BESIDE
async def test_a_change_beside_a_write_in_the_middle_loses_neither_event_nor_end(
    host: Any,
) -> None:
    """One lost write once left the run open: each later event was refused as well."""
    _at_event(host, 2, _changed_once, last=2)
    task, item, events = await _done(host)
    assert item["metadata"]["note"] == "by another part of arbora"
    assert item["status"] == "succeeded"
    assert task.status.state.value == "completed"
    assert [event["event_seq"] for event in events] == [*range(1, len(events) + 1)]
    assert len(events) > 3 and events[-1]["state"] == "completed"
    streamed = [
        part["text"]
        for event in events
        if event["kind"] == "artifact-update"
        for part in event["artifact"]["parts"]
    ]
    assert "".join(streamed) == "".join(PARTS)
    assert not task_record(task)["events_incomplete"]


@SAID
async def test_an_event_that_is_not_stored_ends_the_run_and_is_named(
    host: Any,
) -> None:
    tries: list[int] = []

    def refuse(*_asked: Any) -> Any:
        tries.append(1)
        if len(tries) <= 4:
            _no_store()
        return _asked[1]()

    _at_event(host, 2, refuse, last=2)
    task, item, events = await _done(host)
    assert item["status"] == "failed"
    shown = task_record(task)
    assert (shown["state"], shown["error_code"]) == ("failed", "EVENTS_NOT_STORED")
    assert shown["events_incomplete"]
    assert events[-1]["final"] and events[-1]["state"] == "failed"
    [said] = events[-1]["message"]["parts"]
    assert "could not store what this run did" in said["text"]


@SAID
async def test_a_run_without_any_later_event_says_so_in_its_record(host: Any) -> None:
    """The store of the events stays away; only the item can still be written."""
    send, engine = host.engine._send, host.engine

    async def away(method: str, params: Any, *rest: Any, **more: Any) -> Any:
        begun = any(name == EVENT_NAMESPACE for name, _key in engine.kv)
        if method == "KvCas" and params["namespace"] == EVENT_NAMESPACE and begun:
            _no_store()
        return await send(method, params, *rest, **more)

    engine._send = away
    task, item, events = await _done(host)
    assert [event["state"] for event in events] == ["working"]
    assert item["status"] == "failed"
    shown = task_record(task)
    assert (shown["state"], shown["error_code"]) == ("failed", "EVENTS_NOT_STORED")
    assert shown["events_incomplete"]
