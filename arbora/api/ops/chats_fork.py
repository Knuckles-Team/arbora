"""Fork a conversation from an earlier own user turn (ARBORA-A2A-R001.3.1).

``chats.fork`` creates one new context whose history holds the authorized completed
user and assistant pairs strictly before the source turn, then the edited user text,
and starts one new run. ``chats.fork.get`` reads that record back. The source
context is never changed and no earlier effect runs again.

The source turn is named by the turn identity the conversation storage issued (the
task id of that turn), and its authorship is read from the stored first message of
the turn: never an index, a cached id or a text match. One idempotency key binds one
exact source and edit. The fork record is an explicit state machine
(:data:`FORK_EDGES`): ``admitted`` (the record exists), ``seeded`` (the new context
holds the prefix and the edited turn), ``started`` (the run is accepted). A retry of
the same key resumes from the stored state, so no step runs twice.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Mapping, Sequence
from enum import StrEnum
from types import MappingProxyType
from typing import Any, Protocol

from pydantic import Field

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import _common
from arbora.api.registry import Confirm, OpSpec, Verb

#: The replay owner of the write: the fork record is created once per idempotency key.
NATIVE_IDEMPOTENCY: Mapping[str, str] = MappingProxyType(
    {"chats.fork": "a2a_fork:record-by-idempotency-key"}
)
SCOPE = "chats:own"
EDITED_MAX = 32_000
#: Completed text history is at most 1024 messages: 512 pairs.
MAX_PAIRS = 512
_ID = Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9._:-]+$")


class ForkState(StrEnum):
    ADMITTED = "admitted"
    SEEDED = "seeded"
    STARTED = "started"


class ForkEvent(StrEnum):
    SEED = "seed"
    START = "start"


_S, _E = ForkState, ForkEvent
FORK_EDGES: Mapping[tuple[ForkState, ForkEvent], ForkState] = MappingProxyType(
    {
        (_S.ADMITTED, _E.SEED): _S.SEEDED,
        (_S.SEEDED, _E.START): _S.STARTED,
    }
)


class IllegalForkTransition(RuntimeError):
    code = "FORK_TRANSITION_ILLEGAL"

    def __init__(self, state: ForkState, event: ForkEvent) -> None:
        super().__init__(f"{self.code}: {state} --{event}-->")


def transition(state: ForkState, event: ForkEvent) -> ForkState:
    target = FORK_EDGES.get((state, event))
    if target is None:
        raise IllegalForkTransition(state, event)
    return target


class ForkStorage(Protocol):
    """The conversation storage the fork reads and writes (``EngineA2AStorage``)."""

    async def turns(self, context_id: str) -> list[dict[str, Any]]: ...

    async def read_record(self, name: str) -> tuple[Any, int]: ...

    async def write_record(self, name: str, value: Any, expected: int) -> bool: ...

    async def submit_task_as(
        self, context_id: str, message: dict[str, Any], task_id: str
    ) -> dict[str, Any]: ...

    async def update_task(
        self,
        task_id: str,
        state: str,
        new_artifacts: list[dict[str, Any]] | None = None,
        new_messages: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]: ...

    async def update_context(self, context_id: str, context: Any) -> None: ...


class ForkPort(Protocol):
    """What the host composes: the caller's storage and the one run starter."""

    def storage_for(self, context: Any) -> ForkStorage: ...

    async def start_run(
        self,
        context: Any,
        *,
        context_id: str,
        task_id: str,
        message: dict[str, Any],
    ) -> str:
        """Hand the submitted turn to the run worker; return the run id."""


class ForkParams(_common.Params):
    source_context_id: str = _ID
    source_turn_id: str = _ID
    source_revision: str = _ID
    preview_digest: str = _ID
    edited_text: str = Field(min_length=1, max_length=EDITED_MAX)
    idempotency_key: str = _ID


class ForkGetParams(_common.Params):
    context_id: str = _ID


class ForkLineage(_common.Params):
    source_context_id: str
    source_turn_id: str
    source_revision: str


class ForkResult(_common.Params):
    context_id: str
    lineage: ForkLineage
    run_id: str | None


def _digest(value: Any) -> str:
    raw = json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(raw).hexdigest()


def conversation_revision(turns: Sequence[Mapping[str, Any]]) -> str:
    """The revision of a conversation: it changes when a turn is added or finishes."""
    return _digest(
        [
            [
                t["id"],
                (t.get("status") or {}).get("state"),
                len(t.get("history") or ()),
            ]
            for t in turns
        ]
    )


def preview_digest(
    context_id: str, turn_id: str, revision: str, retained: Sequence[str]
) -> str:
    """The digest of the boundary a person previewed: the source and the retained turns."""
    return _digest([context_id, turn_id, revision, list(retained)])


def _text_of(parts: Any) -> str | None:
    """The one text of a message, or ``None`` when any part is not plain text."""
    if not isinstance(parts, list) or not parts:
        return None
    texts = []
    for part in parts:
        if not isinstance(part, Mapping) or part.get("kind") != "text":
            return None
        text = part.get("text")
        if not isinstance(text, str):
            return None
        texts.append(text)
    joined = "\n".join(texts)
    return joined if joined.strip() else None


def _artifact_text(turn: Mapping[str, Any]) -> str | None:
    """The reply held as artifacts: every artifact one plain text."""
    artifacts = [_text_of(a.get("parts")) for a in turn.get("artifacts") or ()]
    texts = [t for t in artifacts if t]
    return "\n".join(texts) if texts and len(texts) == len(artifacts) else None


def _reply_text(turn: Mapping[str, Any]) -> str | None:
    replies = [m for m in turn.get("history") or () if m.get("role") == "agent"]
    return _text_of(replies[-1].get("parts")) if replies else _artifact_text(turn)


def _pair_of(turn: Mapping[str, Any]) -> tuple[str, str]:
    """One completed text pair of a turn, or ``FORK_PREFIX_UNSUPPORTED``."""
    user = _text_of(((turn.get("history") or [{}])[0]).get("parts"))
    reply = _reply_text(turn)
    done = (turn.get("status") or {}).get("state") == "completed"
    if not done or user is None or reply is None:
        raise OperationRefused("FORK_PREFIX_UNSUPPORTED", {})
    return user, reply


def history_content(pairs: Sequence[tuple[str, str]], run_id: str) -> str:
    """The completed-history envelope the harness package decodes."""
    messages = [
        {"role": role, "text": text}
        for user, reply in pairs
        for role, text in (("user", user), ("assistant", reply))
    ]
    return json.dumps(
        {"version": 1, "phase": "completed", "run_id": run_id, "messages": messages}
    )


def prefix_history(pairs: Sequence[tuple[str, str]], context_id: str) -> list[Any]:
    """The model history of the prefix, validated by the harness decoder."""
    from meristem.harness.conversation_history import decode_completed_history

    if not pairs:  # editing the first turn: an empty prefix
        return []
    if len(pairs) > MAX_PAIRS:
        raise OperationRefused("FORK_PREFIX_UNSUPPORTED", {})
    try:
        return decode_completed_history(
            history_content(pairs, f"fork-source:{context_id}"),
            run_id=f"fork:{context_id}",
        )
    except ValueError:
        raise OperationRefused("FORK_PREFIX_UNSUPPORTED", {}) from None


def _message(role: str, text: str, ident: uuid.UUID) -> dict[str, Any]:
    return {
        "role": role,
        "parts": [{"kind": "text", "text": text}],
        "kind": "message",
        "message_id": str(ident),
    }


def _turn_id(base: uuid.UUID, position: int | str) -> str:
    return str(uuid.uuid5(base, f"turn-{position}"))


def _absent() -> OperationRefused:
    return OperationRefused("NOT_FOUND")


async def _source(
    storage: ForkStorage, params: Mapping[str, Any]
) -> tuple[list[dict[str, Any]], int]:
    """The caller's source turns and the index of the selected own user turn."""
    try:
        turns = await storage.turns(params["source_context_id"])
    except LookupError:
        raise _absent() from None
    chosen = next(
        (i for i, t in enumerate(turns) if t["id"] == params["source_turn_id"]), None
    )
    first = turns[chosen]["history"][0] if chosen is not None else {}
    if chosen is None or first.get("role") != "user":
        raise OperationRefused("FORK_SOURCE_NOT_OWN_USER_TURN", {})
    return turns, chosen


def _boundary(
    turns: list[dict[str, Any]], chosen: int, params: Mapping[str, Any]
) -> list[tuple[str, str]]:
    """The retained pairs, once revision and preview still match what the caller saw."""
    revision = conversation_revision(turns)
    retained = [t["id"] for t in turns[:chosen]]
    shown = preview_digest(
        params["source_context_id"], params["source_turn_id"], revision, retained
    )
    if params["source_revision"] != revision or params["preview_digest"] != shown:
        raise OperationRefused("STALE_REVISION", {})
    return [_pair_of(t) for t in turns[:chosen]]


def _view(record: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "context_id": record["context_id"],
        "lineage": dict(record["lineage"]),
        "run_id": record.get("run_id"),
    }


async def _advance(
    storage: ForkStorage,
    name: str,
    record: dict[str, Any],
    event: ForkEvent,
    **updates: Any,
) -> dict[str, Any]:
    """Move the fork record one edge by compare-and-set; a record another writer moved wins."""
    stored, version = await storage.read_record(name)
    if stored["state"] != record["state"]:
        return dict(stored)
    nxt = {
        **stored,
        **updates,
        "state": transition(ForkState(stored["state"]), event).value,
    }
    if await storage.write_record(name, nxt, version):
        return nxt
    again, _ = await storage.read_record(name)
    return dict(again)


async def _seed(
    storage: ForkStorage,
    record: Mapping[str, Any],
    pairs: Sequence[tuple[str, str]],
    edited: str,
) -> str:
    """Write the prefix turns, the model history and the edited turn once each."""
    new_context, base = record["context_id"], uuid.UUID(record["base"])
    try:
        have = {t["id"] for t in await storage.turns(new_context)}
    except LookupError:
        have = set()
    for position, (user, reply) in enumerate(pairs):
        task_id = _turn_id(base, position)
        if task_id in have:
            continue
        await storage.submit_task_as(
            new_context,
            _message("user", user, uuid.uuid5(base, f"user-{position}")),
            task_id,
        )
        await storage.update_task(
            task_id,
            "completed",
            new_messages=[
                _message("agent", reply, uuid.uuid5(base, f"agent-{position}"))
            ],
        )
    if pairs:
        await storage.update_context(new_context, prefix_history(pairs, new_context))
    edited_id = _turn_id(base, "edited")
    if edited_id not in have:
        await storage.submit_task_as(
            new_context,
            _message("user", edited, uuid.uuid5(base, "edited-message")),
            edited_id,
        )
    return edited_id


async def _admit(
    storage: ForkStorage, name: str, fresh: dict[str, Any]
) -> dict[str, Any]:
    """Create the fork record once; a lost race answers the record that won."""
    if await storage.write_record(name, fresh, 0):
        return fresh
    stored, _ = await storage.read_record(name)
    return dict(stored)


def _request_digest(params: Mapping[str, Any]) -> str:
    keys = (
        "source_context_id",
        "source_turn_id",
        "source_revision",
        "preview_digest",
        "edited_text",
    )
    return _digest({key: params[key] for key in keys})


async def handle_chats_fork(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    port = _common.bound_service(
        context, "a2a_fork", reason="the conversation fork port is not composed"
    )
    storage: ForkStorage = port.storage_for(context)
    name = "fork/" + hashlib.sha256(params["idempotency_key"].encode()).hexdigest()
    request = _request_digest(params)
    record, _version = await storage.read_record(name)
    if record is not None and record["request"] != request:
        raise OperationRefused("IDEMPOTENCY_CONFLICT", {})
    if record is not None and record["state"] == ForkState.STARTED.value:
        return _view(record)
    turns, chosen = await _source(storage, params)
    if record is None:
        pairs = _boundary(turns, chosen, params)
        prefix_history(pairs, params["source_context_id"])
        base = uuid.uuid5(
            uuid.NAMESPACE_URL,
            f"{context.caller.tenant}/{context.caller.principal}/{params['idempotency_key']}",
        )
        record = await _admit(
            storage,
            name,
            {
                "request": request,
                "state": ForkState.ADMITTED.value,
                "base": str(base),
                "context_id": f"fork-{base}",
                "run_id": None,
                "lineage": {
                    k: params[k]
                    for k in ("source_context_id", "source_turn_id", "source_revision")
                },
            },
        )
    else:
        pairs = [_pair_of(t) for t in turns[:chosen]]
    return await _finish(context, port, storage, name, dict(record), pairs, params)


async def _finish(
    context: Any,
    port: ForkPort,
    storage: ForkStorage,
    name: str,
    record: dict[str, Any],
    pairs: Sequence[tuple[str, str]],
    params: Mapping[str, Any],
) -> dict[str, Any]:
    """Seed and start from whatever state the record is in."""
    if record["state"] == ForkState.ADMITTED.value:
        task_id = await _seed(storage, record, pairs, params["edited_text"])
        await storage.write_record(f"lineage/{record['context_id']}", {"fork": name}, 0)
        record = await _advance(storage, name, record, ForkEvent.SEED)
    else:
        task_id = _turn_id(uuid.UUID(record["base"]), "edited")
    if record["state"] == ForkState.SEEDED.value:
        message = _message(
            "user",
            params["edited_text"],
            uuid.uuid5(uuid.UUID(record["base"]), "edited-message"),
        )
        message.update({"task_id": task_id, "context_id": record["context_id"]})
        run_id = await port.start_run(
            context, context_id=record["context_id"], task_id=task_id, message=message
        )
        record = await _advance(storage, name, record, ForkEvent.START, run_id=run_id)
    return _view(record)


async def handle_chats_fork_get(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    port = _common.bound_service(
        context, "a2a_fork", reason="the conversation fork port is not composed"
    )
    storage: ForkStorage = port.storage_for(context)
    pointer, _ = await storage.read_record(f"lineage/{params['context_id']}")
    record, _ = await storage.read_record(pointer["fork"]) if pointer else (None, 0)
    if record is None:
        raise _absent()
    return _view(record)


def operations() -> tuple[OpSpec, ...]:
    return (
        _common.build_write_op(
            verb=Verb.WRITE,
            op_id="chats.fork",
            summary="Fork one of my conversations from an earlier prompt of mine",
            examples=("edit an earlier prompt and fork the conversation",),
            params=ForkParams,
            result=ForkResult,
            handler="arbora.api.ops.chats_fork.handle_chats_fork",
            scope=SCOPE,
            confirm=Confirm.NONE,
        ),
        _common.build_read_op(
            op_id="chats.fork.get",
            summary="Read the lineage and run of one of my forked conversations",
            examples=("show where this conversation was forked from",),
            params=ForkGetParams,
            result=ForkResult,
            handler="arbora.api.ops.chats_fork.handle_chats_fork_get",
            scope=SCOPE,
        ),
    )


specs = operations

__all__ = [
    "FORK_EDGES",
    "ForkEvent",
    "ForkState",
    "IllegalForkTransition",
    "conversation_revision",
    "handle_chats_fork",
    "handle_chats_fork_get",
    "operations",
    "preview_digest",
    "transition",
]
