"""Fork a conversation from an earlier own user turn (ARBORA-A2A-R001.3.1).

The engine KV is a stateful in-memory double, so a second storage object over the same
entries is a restart. The fork port is the host's: the caller's storage and one run
starter that records every run it is asked to start.
"""

from __future__ import annotations

import asyncio
from collections.abc import Sized
from types import SimpleNamespace
from typing import Any, cast

import pytest

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import chats_fork as fork
from tests.a2a.test_served_agent import Clock, Kv, host


class Port:
    def __init__(self, storage: Any) -> None:
        self.storage = storage
        self.runs: list[tuple[str, str]] = []

    def storage_for(self, _context: Any) -> Any:
        return self.storage

    async def start_run(
        self, _context: Any, *, context_id: str, task_id: str, message: dict[str, Any]
    ) -> str:
        assert message["parts"][0]["kind"] == "text"
        self.runs.append((context_id, task_id))
        return task_id


def caller(port: Port, principal: str = "person:one") -> Any:
    return SimpleNamespace(
        caller=SimpleNamespace(tenant="tenant:one", principal=principal),
        services={"a2a_fork": port},
    )


def user(text: str) -> dict[str, Any]:
    return {
        "role": "user",
        "parts": [{"kind": "text", "text": text}],
        "kind": "message",
        "message_id": f"u-{text}",
    }


def reply(text: str, parts: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    return {
        "role": "agent",
        "parts": parts or [{"kind": "text", "text": text}],
        "kind": "message",
        "message_id": f"a-{text}",
    }


async def converse(
    storage: Any, context_id: str, turns: list[tuple[str, Any]]
) -> list[str]:
    ids = []
    for question, answer in turns:
        task = await storage.submit_task(context_id, user(question))
        ids.append(task["id"])
        if answer is not None:
            await storage.update_task(task["id"], "completed", new_messages=[answer])
    return ids


async def request(
    storage: Any, context_id: str, turn_id: str, **extra: Any
) -> dict[str, Any]:
    turns = await storage.turns(context_id)
    revision = fork.conversation_revision(turns)
    retained = [t["id"] for t in turns[: [t["id"] for t in turns].index(turn_id)]]
    body: dict[str, Any] = {
        "source_context_id": context_id,
        "source_turn_id": turn_id,
        "source_revision": revision,
        "preview_digest": fork.preview_digest(context_id, turn_id, revision, retained),
        "edited_text": "an edited question",
        "idempotency_key": "key-1",
    }
    return {**body, **extra}


def refused(call: Any) -> str:
    with pytest.raises(OperationRefused) as caught:
        asyncio.run(call)
    return caught.value.code


@pytest.mark.spec("ARBORA-A2A-R001.3.1")
def test_fork_keeps_prefix_binds_lineage_replays_by_key_and_leaves_source_unchanged() -> (
    None
):
    kv, clock = Kv(), Clock()
    storage = host(kv, "person:one", clock)
    port = Port(storage)
    ctx = caller(port)

    async def scenario() -> None:
        ids = await converse(
            storage,
            "src",
            [("one", reply("r1")), ("two", reply("r2")), ("three", reply("r3"))],
        )
        before = await storage.turns("src")
        params = await request(storage, "src", ids[1])
        first = await fork.handle_chats_fork(ctx, params, None)  # type: ignore[arg-type]
        assert first["lineage"] == {
            "source_context_id": "src",
            "source_turn_id": ids[1],
            "source_revision": params["source_revision"],
        }
        assert first["run_id"] and len(port.runs) == 1
        new = first["context_id"]
        # The prefix is the one completed pair before the source turn, then the edit.
        forked = await storage.turns(new)
        texts = [
            (t["history"][0]["parts"][0]["text"], t["status"]["state"]) for t in forked
        ]
        assert texts == [("one", "completed"), ("an edited question", "submitted")]
        assert forked[0]["history"][1]["parts"][0]["text"] == "r1"
        assert len(cast(Sized, await storage.load_context(str(new)))) == 2
        # A repeat of the key returns the stored result and starts nothing.
        assert await fork.handle_chats_fork(ctx, params, None) == first  # type: ignore[arg-type]
        assert len(port.runs) == 1
        # A restart reads the same record.
        again = Port(host(kv, "person:one", clock))
        got = await fork.handle_chats_fork_get(caller(again), {"context_id": new}, None)  # type: ignore[arg-type]
        assert got == first
        # Changed content under the same key conflicts.
        changed = {**params, "edited_text": "something else"}
        with pytest.raises(OperationRefused) as conflict:
            await fork.handle_chats_fork(ctx, changed, None)  # type: ignore[arg-type]
        assert conflict.value.code == "IDEMPOTENCY_CONFLICT"
        # The source is untouched and a first-turn fork has an empty prefix.
        assert await storage.turns("src") == before
        head = await request(storage, "src", ids[0], idempotency_key="key-2")
        second = await fork.handle_chats_fork(ctx, head, None)  # type: ignore[arg-type]
        assert len(await storage.turns(second["context_id"])) == 1
        assert await storage.load_context(second["context_id"]) is None

    asyncio.run(scenario())


@pytest.mark.spec("ARBORA-A2A-R001.3.1")
def test_fork_refuses_stale_unsupported_foreign_and_non_user_sources() -> None:
    kv, clock = Kv(), Clock()
    storage = host(kv, "person:one", clock)
    ctx = caller(Port(storage))
    attachment = reply("", [{"kind": "file", "file": {"uri": "x"}}])

    async def scenario() -> list[str]:
        ids = await converse(
            storage, "src", [("one", reply("r1")), ("two", attachment), ("three", None)]
        )
        codes = []
        for params in (
            await request(storage, "src", ids[2]),  # prefix holds an attachment
            await request(storage, "src", ids[0], source_revision="0" * 64),
            await request(storage, "src", ids[0], preview_digest="f" * 64),
            await request(storage, "src", ids[0], source_turn_id="not-a-turn"),
        ):
            try:
                await fork.handle_chats_fork(ctx, params, None)  # type: ignore[arg-type]
            except OperationRefused as exc:
                codes.append(exc.code)
        other = caller(Port(host(kv, "person:two", clock)), "person:two")
        try:
            await fork.handle_chats_fork(
                other,
                await request(storage, "src", ids[0]),
                None,  # type: ignore[arg-type]
            )
        except OperationRefused as exc:
            codes.append(exc.code)
        try:
            await fork.handle_chats_fork_get(other, {"context_id": "src"}, None)  # type: ignore[arg-type]
        except OperationRefused as exc:
            codes.append(exc.code)
        return codes

    assert asyncio.run(scenario()) == [
        "FORK_PREFIX_UNSUPPORTED",
        "STALE_REVISION",
        "STALE_REVISION",
        "FORK_SOURCE_NOT_OWN_USER_TURN",
        "NOT_FOUND",
        "NOT_FOUND",
    ]


@pytest.mark.spec("ARBORA-A2A-R001.3.1")
def test_fork_record_moves_only_along_its_edges() -> None:
    assert fork.transition(fork.ForkState.ADMITTED, fork.ForkEvent.SEED) is (
        fork.ForkState.SEEDED
    )
    assert fork.transition(fork.ForkState.SEEDED, fork.ForkEvent.START) is (
        fork.ForkState.STARTED
    )
    for state in fork.ForkState:
        for event in fork.ForkEvent:
            if (state, event) not in fork.FORK_EDGES:
                with pytest.raises(fork.IllegalForkTransition):
                    fork.transition(state, event)
