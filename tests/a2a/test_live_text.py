"""The live text of a run beside its stored events."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic_ai.messages import PartDeltaEvent, TextPartDelta

from arbora.a2a import live_text
from arbora.a2a.application import _event_frames
from arbora.a2a.event_log import A2AEventStreams
from arbora.a2a.live_text import Waiter
from arbora.a2a.run_events import RunEventObserver
from arbora.api.invoke.screening import screen_settings
from arbora.core.call_secrets import call_secrets, current_secrets
from arbora.core.settings import RuntimeConfig
from tests.a2a._door import SignedIn
from tests.a2a.test_event_log import (
    ITEM,
    TASK,
    _Authority,
    _claim,
    _draft,
    _engine,
    _log,
    bound,  # noqa: F401 - the session fixture
)

pytestmark = pytest.mark.spec("ARBORA-A2A-R001.4.2")


def _observer(publish: Any, show: Any) -> RunEventObserver:
    screen = screen_settings(RuntimeConfig())
    return RunEventObserver(
        publish, task_id=TASK, context_id="c", screen=screen, show=show
    )


async def _say(observer: RunEventObserver, text: str) -> None:
    await observer(PartDeltaEvent(index=0, delta=TextPartDelta(text)))


async def test_a_frame_has_the_text_after_the_stored_one_and_no_secret(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(live_text, "_EVERY_S", 0.0)
    stored: list[Any] = []
    shown: list[dict[str, Any]] = []

    async def publish(draft: dict[str, Any]) -> None:
        stored.append(draft["artifact"]["parts"][0]["text"])

    observer = _observer(publish, shown.append)
    with call_secrets():
        current_secrets().learn(["blue garden wall"])
        await _say(observer, "The door is blue ")
        await _say(observer, "garden wall, and so on ")
        assert stored == []
        await _say(observer, "word " * 120)
        await _say(observer, "next one ")
    assert [one["offset"] for one in shown] == [0, 0, len(stored[0])]
    assert shown[0]["text"] == "The door is "
    assert "[REDACTED_SECRET], and" in shown[1]["text"]
    assert shown[2]["text"] == "next one "
    assert "garden" not in json.dumps(shown)


async def test_frames_come_no_faster_than_a_person_reads_them() -> None:
    shown: list[Any] = []

    async def publish(_draft: dict[str, Any]) -> None:
        raise AssertionError("nothing is stored for so little text")

    observer = _observer(publish, shown.append)
    for _ in range(100):
        await _say(observer, "a ")
    assert len(shown) == 1


async def test_a_stream_sends_the_newest_frame_and_reads_the_log_only_for_events(
    bound: None,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = _engine()
    log = _log(engine)
    claim = _claim(engine)
    stream = await A2AEventStreams(log, _Authority(engine)).resume_from_cursor(TASK)
    assert stream is not None
    reads = 0
    batch = stream.batch

    async def counted() -> list[dict[str, Any]]:
        nonlocal reads
        reads += 1
        return await batch()

    monkeypatch.setattr(stream, "batch", counted)

    async def admitted() -> None:
        return None

    frames = _event_frames(None, stream, SignedIn().caller, "r", admitted)

    async def following() -> dict[str, Any]:
        text = (await anext(frames)).decode()
        assert ("id: " in text) is ("event_seq" in text)
        return json.loads(text.partition("data: ")[2])["result"]

    names = {"task_id": TASK, "context_id": "c"}
    waiting = asyncio.create_task(following())
    while reads == 0 and not waiting.done():
        await asyncio.sleep(0)
    for _ in range(20):
        await asyncio.sleep(0)
    for number in range(3):  # The stream had no time between them, so one is enough.
        log.show(ITEM, {**names, "offset": 0, "text": f"text {number}"})
    first = await waiting
    assert first["metadata"]["arbora"]["live"] == {"offset": 0, "text": "text 2"}
    assert (first["kind"], first["final"]) == ("status-update", False)
    assert reads == 1
    log.show(ITEM, {**names, "offset": 0, "text": "over"})
    await log.publish(ITEM, _draft(), claim=claim)
    assert (await following())["metadata"]["event_seq"] == 1
    await frames.aclose()


def test_a_stored_event_ends_the_frame_before_it() -> None:
    waiter = Waiter()
    waiter.reading()
    waiter.show({"text": "old"})
    waiter.note_stored()
    assert waiter.take_live() is None and waiter.is_set()


def test_a_frame_that_nobody_watches_is_dropped(bound: None) -> None:  # noqa: F811
    log = _log(_engine())
    log.show(ITEM, {"text": "nobody"})
    assert vars(log)["_waiters"] == SimpleNamespace(_waiters={})._waiters
