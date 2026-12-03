"""Fork a conversation from an earlier own user turn (ARBORA-A2A-R001.3.2)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from arbora.a2a import fork
from arbora.a2a.fork import ConversationForks
from arbora.a2a.storage import EngineA2AStorage
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import chats_fork
from arbora.core.a2a_errors import A2AForkRefused

OPS = {op.id: op for op in chats_fork.operations()}


class Kv:
    """An in-memory engine KV answering the methods the storage sends."""

    def __init__(self) -> None:
        self.rows: dict[str, tuple[bytes, int]] = {}

    async def __call__(self, method: str, params: dict[str, Any], key: Any) -> Any:
        if method == "KvGet":
            row = self.rows.get(params["key"])
            return {} if row is None else {"value": row[0], "version": row[1]}
        if method == "KvCas":
            _old, version = self.rows.get(params["key"], (b"", 0))
            if version != params["expected_version"]:
                return {"swapped": False}
            self.rows[params["key"]] = (params["new"], version + 1)
            return {"swapped": True}
        if method == "KvScan":
            keys = sorted(k for k in self.rows if k.startswith(params["prefix"]))
            return {
                "entries": [{"key": k, "value": self.rows[k][0]} for k in keys],
                "next_cursor": None,
            }
        raise AssertionError(method)


async def _never(*_args: Any) -> str:
    raise AssertionError("no run starts")


def _message(role: str, text: str, mid: str) -> dict[str, Any]:
    return {
        "kind": "message",
        "role": role,
        "messageId": mid,
        "parts": [{"kind": "text", "text": text}],
    }


async def _seed(storage: EngineA2AStorage, context_id: str, turns: int) -> None:
    for n in range(turns):
        task = await storage.submit_task(context_id, _message("user", f"q{n}", f"u{n}"))
        await storage.update_task(
            task["id"], "completed", new_messages=[_message("agent", f"a{n}", f"g{n}")]
        )


def _world(principal: str = "alice") -> tuple[Kv, EngineA2AStorage, Any, list[tuple]]:
    kv = Kv()
    clock = iter(range(1, 10_000))
    storage = EngineA2AStorage(
        kv,
        tenant=lambda: "t",
        principal=lambda: principal,
        clock=lambda: float(next(clock)),
    )
    started: list[tuple] = []

    async def start(context_id: str, text: str, key: str) -> str:
        started.append((context_id, text, key))
        return f"run-{len(started)}"

    ctx = SimpleNamespace(
        caller=SimpleNamespace(tenant="t", principal=principal, session=None),
        services={"a2a_forks": ConversationForks(storage, start)},
    )
    return kv, storage, ctx, started


async def _params(storage: EngineA2AStorage, turn: str, text: str, key: str) -> dict:
    tasks = await storage.context_tasks("src")
    assert tasks is not None
    prefix, source = fork._split(tasks, turn)
    return {
        "source_context_id": "src",
        "source_turn_id": turn,
        "source_revision": fork.revision_of(tasks),
        "preview_digest": fork.preview_digest(prefix, source),
        "edited_text": text,
        "idempotency_key": key,
    }


@pytest.mark.spec("ARBORA-A2A-R001.3.2")
@pytest.mark.asyncio
async def test_fork_keeps_prefix_binds_lineage_replays_by_key_and_leaves_source_unchanged() -> (
    None
):
    kv, storage, ctx, started = _world()
    await _seed(storage, "src", 3)
    before = {k: v for k, v in kv.rows.items() if "/src/" in k}
    params = await _params(storage, "u2", "edited", "k1")
    forked = (await chats_fork.handle_chats_fork(ctx, params, OPS["chats.fork"]))[
        "value"
    ]
    assert forked["run_id"] == "run-1"
    assert forked["lineage"] == {
        "source_context_id": "src",
        "source_turn_id": "u2",
        "source_revision": 6,
    }
    # The new context holds the two completed pairs before the source turn only.
    kept = await storage.context_tasks(forked["context_id"])
    assert kept is not None
    texts = [m["parts"][0]["text"] for t in kept for m in t["history"]]
    assert texts == ["q0", "a0", "q1", "a1"]
    assert started == [(forked["context_id"], "edited", "k1")]  # one run, edited text
    # The source context is never changed.
    assert {k: v for k, v in kv.rows.items() if "/src/" in k} == before
    # A repeat returns the stored result and starts nothing; other content conflicts.
    again = (await chats_fork.handle_chats_fork(ctx, params, OPS["chats.fork"]))[
        "value"
    ]
    assert again == forked and len(started) == 1
    with pytest.raises(OperationRefused) as conflict:
        await chats_fork.handle_chats_fork(
            ctx, {**params, "edited_text": "other"}, OPS["chats.fork"]
        )
    assert conflict.value.code == "IDEMPOTENCY_CONFLICT"
    got = await chats_fork.handle_chats_fork_get(
        ctx, {"context_id": forked["context_id"]}, OPS["chats.fork.get"]
    )
    assert got["value"] == forked


@pytest.mark.spec("ARBORA-A2A-R001.3.2")
@pytest.mark.asyncio
async def test_fork_refusals_and_foreign_contexts_answer_as_absent() -> None:
    _kv, storage, ctx, started = _world()
    await _seed(storage, "src", 2)
    good = await _params(storage, "u1", "x", "k1")
    for turn, code in (
        ("g0", "FORK_SOURCE_NOT_OWN_USER_TURN"),
        ("nope", "FORK_SOURCE_NOT_OWN_USER_TURN"),
    ):
        with pytest.raises(OperationRefused) as refused:
            await chats_fork.handle_chats_fork(
                ctx,
                {**good, "source_turn_id": turn, "idempotency_key": turn},
                OPS["chats.fork"],
            )
        assert refused.value.code == code
    for change in ({"source_revision": 99}, {"preview_digest": "0" * 64}):
        with pytest.raises(OperationRefused) as stale:
            await chats_fork.handle_chats_fork(
                ctx, {**good, **change, "idempotency_key": "s"}, OPS["chats.fork"]
            )
        assert stale.value.code == "STALE_REVISION"
    # An incomplete or non-text prefix is unsupported.
    task = await storage.submit_task(
        "src",
        {
            "kind": "message",
            "role": "user",
            "messageId": "ufile",
            "parts": [{"kind": "file", "file": {}}],
        },
    )
    assert task["id"]
    tasks = await storage.context_tasks("src")
    assert tasks is not None
    with pytest.raises(A2AForkRefused) as unsupported:
        fork._split(tasks, "u1")  # prefix is fine: the file turn is after u1
        fork._split(tasks, "ufile")
    assert unsupported.value.code == "FORK_PREFIX_UNSUPPORTED"
    assert started == []
    # Another principal sees the source as absent, and no fork is readable.
    _kv2, _s2, other, _ = _world("mallory")
    other.services["a2a_forks"] = ConversationForks(
        EngineA2AStorage(_kv, tenant=lambda: "t", principal=lambda: "mallory"), _never
    )
    with pytest.raises(OperationRefused) as absent:
        await chats_fork.handle_chats_fork(other, good, OPS["chats.fork"])
    assert absent.value.code == "NOT_FOUND"
