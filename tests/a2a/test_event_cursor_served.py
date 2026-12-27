"""Streaming and resubscribe over the served HTTP A2A route (ARBORA-A2A-R001.4.1)."""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any

import httpx
import pytest

from arbora.security.actor_context import SessionUse
from tests.a2a._door import host_door
from tests.a2a._route_support import bind_route_decision, bind_run_models
from tests.test_agents_run_end_to_end import FakeEngine, engine  # noqa: F401

pytestmark = pytest.mark.usefixtures("linked_subjects")

_TOKENS = {
    "fixture-verified": ("person:one", "tenant:one"),
    "fixture-foreign": ("person:one", "tenant:two"),
    "fixture-colleague": ("person:two", "tenant:one"),
}


def _served(
    monkeypatch: pytest.MonkeyPatch,
    gate: asyncio.Event,
    started: asyncio.Event,
    served_engine: FakeEngine,
) -> Any:
    from pydantic_ai.messages import ModelResponse, TextPart
    from pydantic_ai.models.function import FunctionModel

    from arbora.security import request_identity
    from arbora.security.actor_context import ActorContext, ActorType

    monkeypatch.setenv("AUTH_JWT_AUDIENCE", "arbora-fixture")
    monkeypatch.setenv("KG_POLICY_VERSION", "policy:fixture")

    async def credential_owner(credential: str, **_kw) -> ActorContext:
        person, tenant = _TOKENS[credential]
        return ActorContext(
            actor_id=person,
            actor_type=ActorType.HUMAN,
            tenant_id=tenant,
            authenticated=True,
            roles=("kg:read", "kg:write"),
            credential_expires_at=int(time.time()) + 3600,
            used_by=SessionUse.REQUEST,
        )

    monkeypatch.setattr(request_identity, "actor_from_bearer_token", credential_owner)

    async def gated_model(messages: Any, info: Any) -> ModelResponse:
        started.set()
        await gate.wait()
        return ModelResponse(parts=[TextPart("the reply, key sk-" + "Zz9" * 8)])

    async def gated_stream(messages: Any, info: Any) -> Any:
        started.set()
        await gate.wait()
        yield "the reply, "
        yield "key sk-" + "Zz9" * 8

    bind_run_models(
        monkeypatch,
        lambda _id: FunctionModel(gated_model, stream_function=gated_stream),
        served_engine,
    )
    bind_route_decision(monkeypatch)
    return host_door()


def _headers(token: str = "fixture-verified", key: str = "") -> dict[str, str]:
    headers = {"Authorization": f"Bearer {token}", "X-Request-Id": "request:served"}
    if key:
        headers["Idempotency-Key"] = key
    return headers


def _rpc(method: str, params: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": method, "method": method, "params": params}


def _frames(text: str) -> list[tuple[str | None, dict[str, Any]]]:
    """The ``(id, json-rpc body)`` of each server-sent event."""
    frames = []
    for block in filter(None, text.split("\n\n")):
        lines = dict(line.split(": ", 1) for line in block.splitlines())
        frames.append((lines.get("id"), json.loads(lines["data"])))
    return frames


@pytest.mark.spec("ARBORA-A2A-R001.4.1", "ARBORA-A2A-R001.2.1")
def test_stream_disconnect_and_resubscribe_from_a_mid_cursor_get_exactly_the_rest(
    engine: FakeEngine,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gate, started = asyncio.Event(), asyncio.Event()
    app = _served(monkeypatch, gate, started, engine)
    message = {
        "role": "user",
        "messageId": "message-stream",
        "parts": [{"kind": "text", "text": "stream me an answer"}],
        "metadata": {"agent_name": "helper"},
    }

    async def scenario() -> dict[str, Any]:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://served"
        ) as client:
            card = (
                await client.get("/.well-known/agent-card.json", headers=_headers())
            ).json()
            # Stream, then disconnect while the run is still working.
            stream = asyncio.create_task(
                client.post(
                    "/a2a",
                    headers=_headers(key="stream-1"),
                    json=_rpc("message/stream", {"message": message}),
                )
            )
            await started.wait()
            stream.cancel()
            with pytest.raises(asyncio.CancelledError):
                await stream
            # The caller lost its response, so it finds its task by listing.
            listed = (
                await client.post(
                    "/a2a", headers=_headers(), json=_rpc("tasks/list", {})
                )
            ).json()
            task_id = listed["result"]["tasks"][0]["id"]
            gate.set()
            rest = await client.post(
                "/a2a",
                headers=_headers(),
                json=_rpc("tasks/resubscribe", {"id": task_id, "afterSeq": 1}),
            )
            whole = await client.post(
                "/a2a",
                headers=_headers(),
                json=_rpc("tasks/resubscribe", {"id": task_id, "afterSeq": 0}),
            )
            done = await client.post(
                "/a2a",
                headers=_headers(),
                json=_rpc("tasks/resubscribe", {"id": task_id, "afterSeq": 4}),
            )
            ahead = await client.post(
                "/a2a",
                headers=_headers(),
                json=_rpc("tasks/resubscribe", {"id": task_id, "afterSeq": 9}),
            )
            absent = await client.post(
                "/a2a",
                headers=_headers(),
                json=_rpc("tasks/resubscribe", {"id": "a2a-" + "d" * 64}),
            )
            foreign = await client.post(
                "/a2a",
                headers=_headers("fixture-foreign"),
                json=_rpc("tasks/resubscribe", {"id": task_id}),
            )
            return {
                "card": card,
                "rest": rest,
                "whole": whole,
                "done": done,
                "ahead": ahead,
                "absent": absent,
                "foreign": foreign,
            }

    out = asyncio.run(scenario())

    assert out["card"]["capabilities"]["streaming"] is True
    whole = _frames(out["whole"].text)
    assert [frame_id for frame_id, _ in whole] == ["1", "2", "3", "4"]
    events = [body["result"] for _, body in whole]
    assert [e["metadata"]["event_seq"] for e in events] == [1, 2, 3, 4]
    assert [e["kind"] for e in events] == [
        "status-update",
        "artifact-update",
        "artifact-update",
        "status-update",
    ]
    assert events[0]["status"]["state"] == "working" and events[0]["final"] is False
    assert events[3]["status"]["state"] == "completed" and events[3]["final"] is True
    # The answer streams as chunks of one artifact; the last chunk closes it.
    assert [(e["append"], e["lastChunk"]) for e in events[1:3]] == [
        (False, False),
        (True, True),
    ]
    reply = "".join(e["artifact"]["parts"][0]["text"] for e in events[1:3])
    assert reply == "the reply, key [REDACTED]"  # the redactor ran before delivery
    # Resubscribing from the mid cursor yields exactly the rest, each once.
    assert _frames(out["rest"].text) == whole[1:]
    assert out["done"].status_code == 200 and out["done"].text == ""
    assert out["ahead"].status_code == 409
    assert out["ahead"].json()["error"]["code"] == -32010
    # An unknown task and another tenant's task answer identically.
    assert out["absent"].status_code == out["foreign"].status_code == 404
    assert out["absent"].json()["error"] == out["foreign"].json()["error"]
    assert out["absent"].json()["error"]["code"] == -32001


def _stored(frames: list[Any]) -> list[str]:
    """The numbers of the stored events; every frame without one is live text."""
    live = [body["result"] for frame_id, body in frames if frame_id is None]
    assert all(frame["metadata"]["arbora"]["live"]["text"] for frame in live)
    return [frame_id for frame_id, _ in frames if frame_id is not None]


@pytest.mark.spec("ARBORA-A2A-R001.4.1")
def test_message_stream_sends_then_streams_the_events_in_order(
    engine: FakeEngine,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gate, started = asyncio.Event(), asyncio.Event()
    gate.set()
    app = _served(monkeypatch, gate, started, engine)
    message = {
        "role": "user",
        "messageId": "message-stream-2",
        "parts": [{"kind": "text", "text": "answer in one go"}],
        "metadata": {"agent_name": "helper"},
    }

    async def scenario() -> httpx.Response:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://served"
        ) as client:
            return await client.post(
                "/a2a",
                headers=_headers(key="stream-2"),
                json=_rpc("message/stream", {"message": message}),
            )

    response = asyncio.run(scenario())
    assert response.headers["content-type"].startswith("text/event-stream")
    frames = _frames(response.text)
    # The admitted task first, then each durable event under its event_seq.
    assert frames[0][0] is None and frames[0][1]["result"]["kind"] == "task"
    assert _stored(frames[1:]) == ["1", "2", "3", "4"]
    assert frames[-1][1]["result"]["final"] is True


@pytest.mark.spec("ARBORA-A2A-R001.4.1", "ARBORA-A2A-R022.3")
def test_a_reply_goes_to_the_caller_of_its_run_only(
    engine: FakeEngine,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Another person of the same tenant gets the answer of an unknown task."""
    gate, started = asyncio.Event(), asyncio.Event()
    gate.set()
    app = _served(monkeypatch, gate, started, engine)
    message = {
        "role": "user",
        "messageId": "message-stream-3",
        "parts": [{"kind": "text", "text": "answer only me"}],
        "metadata": {"agent_name": "helper"},
    }

    async def scenario() -> dict[str, Any]:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://served"
        ) as client:

            async def ask(token: str, method: str, params: dict[str, Any]) -> Any:
                return await client.post(
                    "/a2a", headers=_headers(token), json=_rpc(method, params)
                )

            stream = await client.post(
                "/a2a",
                headers=_headers(key="stream-3"),
                json=_rpc("message/stream", {"message": message}),
            )
            task_id = _frames(stream.text)[0][1]["result"]["id"]
            reads = ("tasks/get", "tasks/resubscribe")
            return {
                "own": [
                    await ask("fixture-verified", read, {"id": task_id})
                    for read in reads
                ],
                "other": [
                    await ask("fixture-colleague", read, {"id": task_id})
                    for read in reads
                ],
                "listed": await ask("fixture-colleague", "tasks/list", {}),
            }

    out = asyncio.run(scenario())
    task, events = out["own"]
    assert task.json()["result"]["status"]["state"] == "completed"
    assert "the reply" in events.text
    for answer in out["other"]:
        assert answer.status_code == 404
        assert answer.json()["error"]["code"] == -32001
        assert "the reply" not in answer.text
    assert out["listed"].json()["result"]["tasks"] == []
