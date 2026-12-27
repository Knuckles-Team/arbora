"""The durable A2A event cursor and run-event publisher (ARBORA-A2A-R001.2).

Every A2A-visible run event (a status update or an artifact update) is written
to the engine with its ``event_seq`` before it is delivered. The record lives in
the engine's versioned KV store. The per-task ``event_seq`` lives in the
WorkItem metadata and advances by one compare-and-set under the lease fence, so
two writers cannot both claim a sequence and a restart loses nothing. Nothing
here holds correctness in process memory: the in-process signals only wake a
waiting stream, which then re-reads the durable record.

Every payload passes the one output redactor before it is written
(``arbora.api.invoke.screening``).
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from types import MappingProxyType
from typing import Any, Protocol
from weakref import WeakValueDictionary

from arbora.api.invoke.screening import redact_result, screen_settings
from arbora.core.call_secrets import hidden
from arbora.core.process_kv import ProcessKv
from arbora.core.settings import RuntimeConfig

from .live_text import Waiter

__all__ = [
    "EVENTS_LOST_KEY",
    "FAILURE_KEY",
    "PEER_TENANT_KEY",
    "terminal_state",
    "A2AEventFenceLost",
    "A2AEventGap",
    "A2AEventConsumerTooSlow",
    "A2AEventLog",
    "A2AEventStore",
    "A2AEventStream",
    "A2AEventStreams",
    "EngineKvEventStore",
    "StreamClock",
    "SystemStreamClock",
    "wire_event",
]

logger = logging.getLogger(__name__)

#: The WorkItem metadata key that holds the highest committed ``event_seq``.
EVENT_SEQ_KEY = "a2a_event_seq"
#: The engine KV namespace that holds the event records.
EVENT_NAMESPACE = "a2a_events"
#: A lease-less writer (a cancellation) outranks any run's fencing token.
_EXTERNAL_FENCE = 2**62
#: The statuses of an item that a worker holds.
_HELD = frozenset({"leased", "running"})
#: The waits before an event is written again, all within the hold of a run.
_AGAIN_S = (0.2, 1.0, 5.0)
_NOT_YET = "an event of %s was not written yet"
_READ_BATCH = 64
_POLL_SECONDS = 1.0
#: The A2A state each terminal WorkItem status projects to (the ``tasks/get`` view).
_TERMINAL_STATE = MappingProxyType(
    {
        "succeeded": "completed",
        "failed": "failed",
        "cancelled": "canceled",
        "dead_letter": "failed",
    }
)
_DEFAULT_BUFFER_EVENTS = 256
#: The WorkItem metadata key that marks a ``cancelled`` item as a failed run: the
#: engine finishes an item whose reclaim was refused with ``CancelWorkItem``
#: (``ARBORA-A2A-R001.2.2``), and the run's A2A state is ``failed``.
FAILURE_KEY = "a2a_failure"
#: The WorkItem metadata key of a run with an event that could not be stored.
EVENTS_LOST_KEY = "a2a_events_lost"
#: The WorkItem metadata key of the calling peer's tenant, when the admission knew it.
PEER_TENANT_KEY = "a2a_peer_tenant"


def terminal_state(item: Mapping[str, Any]) -> str | None:
    """The A2A state a terminal WorkItem projects to, or ``None`` while it runs."""
    status = str(item.get("status"))
    metadata = item.get("metadata")
    if (
        status == "cancelled"
        and isinstance(metadata, Mapping)
        and metadata.get(FAILURE_KEY)
    ):
        return "failed"
    return _TERMINAL_STATE.get(status)


class A2AEventGap(RuntimeError):
    """The requested cursor is ahead of the log or a record is missing."""


class A2AEventConsumerTooSlow(A2AEventGap):
    """A caught-up consumer fell more than the stream buffer behind the log."""


class A2AEventFenceLost(RuntimeError):
    """Another writer owns the sequence; this writer did not publish."""


class StreamClock(Protocol):
    """The injected time and wake-up source; tests never sleep."""

    def now_ms(self) -> int: ...

    async def wait(self, signal: asyncio.Event, timeout_s: float) -> None:
        """Return when ``signal`` is set or ``timeout_s`` has elapsed."""


class SystemStreamClock:
    def now_ms(self) -> int:
        return int(time.time() * 1000)

    async def wait(self, signal: asyncio.Event, timeout_s: float) -> None:
        try:
            await asyncio.wait_for(signal.wait(), timeout_s)
        except TimeoutError:
            return


class A2AEventStore(Protocol):
    """Versioned records keyed by task and sequence (the engine KV shape)."""

    async def get(self, key: str) -> tuple[dict[str, Any], int] | None: ...

    async def cas(
        self, key: str, expected_version: int, record: dict[str, Any]
    ) -> bool: ...


class EngineKvEventStore(ProcessKv):
    """``A2AEventStore`` in the records of arbora's process.

    A reader gets here only with an item that the authority found to be its own.
    """

    def __init__(self, engine_provider: Callable[[], Any]) -> None:
        super().__init__(engine_provider, EVENT_NAMESPACE)

    def _write_key(self, key: str, expected_version: int, raw: bytes) -> str:
        """The key names the version that it replaces, so one record follows it.

        A second one with other words is refused by name, and nobody acts on it twice.
        """
        return f"a2a-event:{key}:{expected_version}:{len(raw)}"


#: The hand-off state each A2A task state reports to the observer log (ARBORA-OPS-R960.10).
_HANDOFF_STATE = MappingProxyType(
    {
        "submitted": "accepted",
        "completed": "completed",
        "failed": "failed",
        "canceled": "failed",
        "rejected": "rejected",
    }
)


def _handoff_attrs(
    item: Mapping[str, Any], extra: Mapping[str, Any] | None
) -> dict[str, str]:
    """The peer, direction and (when known) peer tenant of a hand-off; never the message."""
    attrs = {"peer": str(item.get("created_by") or ""), "direction": "in"}
    stored = item.get("metadata")
    known = {**(stored if isinstance(stored, Mapping) else {}), **(extra or {})}
    peer_tenant = known.get(PEER_TENANT_KEY)
    if isinstance(peer_tenant, str) and peer_tenant:
        attrs["peer_tenant"] = peer_tenant
    return attrs


def _emit_handoff(
    item: Mapping[str, Any],
    record: Mapping[str, Any],
    extra: Mapping[str, Any] | None = None,
) -> None:
    """One ``a2a_handoff`` event for a committed task state change; never the message."""
    state = (
        _HANDOFF_STATE.get(str(record.get("state")))
        if record.get("kind") == "status-update"
        else None
    )
    if state is None:
        return
    from arbora.observer.emit import ObserverKind, emit

    attrs = _handoff_attrs(item, extra)
    emit(
        ObserverKind.A2A_HANDOFF,
        f"urn:arbora:task:{item['work_item_id']}",
        state,
        attrs=attrs,
        tenant=str(item["tenant"]) if item.get("tenant") else None,
    )


def _without_secrets(draft: Mapping[str, Any]) -> dict[str, Any]:
    """The event without a secret of the run; its names and its state stay as they are."""
    content = {name: draft[name] for name in ("artifact", "message") if name in draft}
    return {**draft, **{name: hidden(part) for name, part in content.items()}}


def _key(item_id: str, seq: int) -> str:
    return f"{item_id}/{seq:012d}"


def wire_event(record: Mapping[str, Any]) -> dict[str, Any]:
    """Project one stored record as the A2A event it carries."""
    metadata = {"event_seq": record["event_seq"]}
    base = {
        "taskId": record["task_id"],
        "contextId": record["context_id"],
        "metadata": metadata,
    }
    if record["kind"] == "artifact-update":
        return {
            **base,
            "kind": "artifact-update",
            "artifact": record["artifact"],
            "append": bool(record.get("append", False)),
            "lastChunk": bool(record.get("last_chunk", True)),
        }
    stamp = datetime.fromtimestamp(record["timestamp_ms"] / 1000, tz=UTC).isoformat()
    status: dict[str, Any] = {"state": record["state"], "timestamp": stamp}
    if record.get("message") is not None:
        status["message"] = record["message"]
    return {
        **base,
        "kind": "status-update",
        "status": status,
        "final": bool(record["final"]),
    }


class _Turns:
    """One writer after the other for the events of one item in this process."""

    def __init__(self) -> None:
        self._locks: WeakValueDictionary[tuple[int, str], asyncio.Lock] = (
            WeakValueDictionary()
        )

    def of(self, item_id: str) -> asyncio.Lock:
        # A lock belongs to its loop; another loop works under another lease.
        key = (id(asyncio.get_running_loop()), item_id)
        return self._locks.setdefault(key, asyncio.Lock())


def _lost(
    item: Mapping[str, Any], claim: Mapping[str, Any] | None
) -> A2AEventFenceLost:
    """The refusal of a writer; the engine names no other worker, so it names itself."""
    mine = claim or {}
    return A2AEventFenceLost(
        f"{item['work_item_id']} is {item.get('status')} and changed under every attempt "
        f"of worker {mine.get('lease_holder_ref')} with token {mine.get('fencing_token')}"
    )


def _require_held(item: Mapping[str, Any], claim: Mapping[str, Any] | None) -> None:
    """Refuse a worker whose run has ended or waits for another one."""
    if claim is not None and item.get("status") not in _HELD:
        raise _lost(item, claim)


def _require_newer(item_id: str, stored: int, mine: int, held: bool) -> None:
    """Refuse to replace the event of a writer with a higher or a foreign equal fence."""
    if stored > mine or (stored == mine and not held):
        raise A2AEventFenceLost(
            f"an event of {item_id} was written under token {stored}; "
            f"this writer has token {mine}"
        )


class A2AEventLog:
    """Durable per-task event sequence, publisher and reader."""

    def __init__(
        self,
        engine_provider: Callable[[], Any],
        *,
        config: RuntimeConfig,
        store: A2AEventStore | None = None,
        clock: StreamClock | None = None,
    ) -> None:
        self._engine_provider = engine_provider
        #: The host settings; the run events and the screen read them.
        self.config = config
        self.store: A2AEventStore = store or EngineKvEventStore(engine_provider)
        self.clock: StreamClock = clock or SystemStreamClock()
        # Wake-up signals of waiting streams. Never read for correctness.
        self._waiters: dict[str, set[Waiter]] = {}
        self._turns = _Turns()

    def _work_engine(self) -> Any:
        engine = self._engine_provider()
        if engine is None:
            raise RuntimeError("Arbora task authority is unavailable")
        return getattr(engine, "_work_item_engine", engine)

    async def _item(self, item_id: str) -> dict[str, Any]:
        from arbora import work_items

        item = await asyncio.to_thread(
            work_items.get_work_item, self._work_engine(), item_id
        )
        if not isinstance(item, dict) or not isinstance(item.get("metadata"), dict):
            raise A2AEventFenceLost("the WorkItem is unavailable")
        return item

    def _sequence_engine(self, claim: Mapping[str, Any] | None) -> Any:
        """The worker that holds ``claim``, else the caller's own engine handle."""
        from .run_worker import worker_of

        return worker_of(claim) or self._work_engine()

    async def publish(
        self,
        item_id: str,
        draft: Mapping[str, Any],
        *,
        claim: Mapping[str, Any] | None,
        metadata: Mapping[str, Any] | None = None,
    ) -> int:
        """Write one event and advance ``event_seq`` under the lease fence.

        ``claim`` is the live lease of the run, or ``None`` for a lease-less
        writer such as a cancellation. ``metadata`` is merged into the item's
        metadata in the same compare-and-set that advances ``event_seq``. Raises
        ``A2AEventFenceLost`` when another writer holds the sequence.
        """
        draft = redact_result(_without_secrets(draft), screen_settings(self.config))[0]
        async with self._turns.of(item_id):
            item, record = await self._stored(item_id, draft, claim, metadata)
            return self._published(item, record, metadata)

    async def note(
        self, item_id: str, notes: Mapping[str, Any], *, claim: Mapping[str, Any]
    ) -> None:
        """Keep ``notes`` in the item without an event, for a run that can not write one."""
        from arbora import work_items

        async with self._turns.of(item_id):
            for wait in (*_AGAIN_S, None):
                item = await self._item_again(item_id, wait)
                if item is None:
                    continue
                _require_held(item, claim)
                if await asyncio.to_thread(
                    work_items.cas_work_item_metadata,
                    self._sequence_engine(claim),
                    item,
                    metadata={**item["metadata"], **notes},
                    claim=claim,
                ):
                    self.notify(item_id)
                    return
            raise _lost(await self._item(item_id), claim)

    async def _stored(
        self,
        item_id: str,
        draft: Mapping[str, Any],
        claim: Mapping[str, Any] | None,
        metadata: Mapping[str, Any] | None,
    ) -> tuple[Mapping[str, Any], dict[str, Any]]:
        """The item and the record of the event once both are stored."""
        mine: dict[str, Any] | None = None
        for wait in (*_AGAIN_S, None):
            item = await self._item_again(item_id, wait)
            if item is None:
                continue
            if mine is not None and await self._is_stored(item, mine):
                return item, mine
            mine = self._next_record(item, draft, claim, mine)
            if await self._advance(item, mine, claim, metadata, wait):
                return item, mine
        raise _lost(await self._item(item_id), claim)

    async def _is_stored(self, item: Mapping[str, Any], record: Any) -> bool:
        """Whether an attempt that got no answer had moved the sequence to its record."""
        sequence = record["event_seq"]
        if item["metadata"].get(EVENT_SEQ_KEY) != sequence:
            return False
        kept = await self.store.get(_key(str(item["work_item_id"]), sequence))
        return kept is not None and kept[0] == record

    async def _item_again(self, item_id: str, wait: float | None) -> Any:
        """The item now; ``None`` when it could not be read and is read again."""
        try:
            return await self._item(item_id)
        except A2AEventFenceLost:
            raise
        except Exception:
            logger.warning(_NOT_YET, item_id, exc_info=True)
            if wait is None:
                raise
            await asyncio.sleep(wait)
            return None

    def _next_record(
        self,
        item: Mapping[str, Any],
        draft: Mapping[str, Any],
        claim: Mapping[str, Any] | None,
        mine: dict[str, Any] | None,
    ) -> dict[str, Any]:
        """The record after the last one; a repeat of the same place says the same."""
        sequence = int(item["metadata"].get(EVENT_SEQ_KEY, 0)) + 1
        if mine is not None and mine["event_seq"] == sequence:
            return mine
        fence = int(claim["fencing_token"]) if claim is not None else _EXTERNAL_FENCE
        return {
            **draft,
            "event_seq": sequence,
            "timestamp_ms": self.clock.now_ms(),
            "fence": fence,
        }

    async def _advance(
        self,
        item: Mapping[str, Any],
        record: dict[str, Any],
        claim: Mapping[str, Any] | None,
        extra: Mapping[str, Any] | None,
        wait: float | None,
    ) -> bool:
        """Write the record and move the sequence; ``False`` when it is tried again.

        The item can change between its read and this write without another worker: a
        renewal moves its status, and other parts of arbora keep notes in it.
        """
        from arbora import work_items

        _require_held(item, claim)
        item_id, sequence = str(item["work_item_id"]), record["event_seq"]
        known = {**item["metadata"], **dict(extra or {}), EVENT_SEQ_KEY: sequence}
        try:
            await self._write(item_id, sequence, record, held=claim is not None)
            applied = await asyncio.to_thread(
                work_items.cas_work_item_metadata,
                self._sequence_engine(claim),
                item,
                metadata=known,
                claim=claim,
            )
        except (A2AEventFenceLost, PermissionError):
            raise
        except Exception:
            logger.warning(_NOT_YET, item_id, exc_info=True)
            if wait is None:
                raise
            await asyncio.sleep(wait)
            return False
        return bool(applied)

    def _published(
        self,
        item: Mapping[str, Any],
        record: Mapping[str, Any],
        extra: Mapping[str, Any] | None,
    ) -> int:
        _emit_handoff(item, record, extra)
        self.notify(str(item["work_item_id"]))
        return int(record["event_seq"])

    def notify(self, item_id: str) -> None:
        """Wake every waiting stream of the task. Waking is never correctness."""
        for waiter in tuple(self._waiters.get(item_id, ())):
            waiter.note_stored()

    def show(self, item_id: str, frame: Mapping[str, Any]) -> None:
        """Show a live frame to the streams of this process; it is stored nowhere."""
        for waiter in tuple(self._waiters.get(item_id, ())):
            waiter.show(frame)

    async def _write(
        self, item_id: str, sequence: int, record: dict[str, Any], *, held: bool
    ) -> None:
        """Write the record unless a writer with a higher fence did, or an equal one.

        The holder of a lease replaces its own record that no sequence reached: the write
        of the sequence after it was lost, and nobody ever read the record.
        """
        key = _key(item_id, sequence)
        existing = await self.store.get(key)
        version = 0
        if existing is not None:
            stored, version = existing
            if stored == record:
                return
            _require_newer(item_id, int(stored.get("fence", 0)), record["fence"], held)
        if not await self.store.cas(key, version, record):
            raise A2AEventFenceLost(
                f"event {sequence} of {item_id} was written by another writer"
            )

    async def read(
        self, item: Mapping[str, Any], after_seq: int, limit: int = _READ_BATCH
    ) -> list[dict[str, Any]]:
        """The committed events after ``after_seq``, in order, at most ``limit``.

        Raises ``A2AEventGap`` for a cursor beyond the committed sequence or a
        committed record the store does not hold.
        """
        committed = int(dict(item["metadata"]).get(EVENT_SEQ_KEY, 0))
        if after_seq > committed:
            raise A2AEventGap("the cursor is ahead of the committed events")
        records: list[dict[str, Any]] = []
        for sequence in range(after_seq + 1, min(committed, after_seq + limit) + 1):
            stored = await self.store.get(_key(str(item["work_item_id"]), sequence))
            if stored is None or stored[0].get("event_seq") != sequence:
                raise A2AEventGap("a committed event is missing from the log")
            records.append(stored[0])
        return records

    async def streamed_text(self, item: Mapping[str, Any], task_id: str) -> str:
        """The first text of the answer that the log holds; empty when there is none.

        A log that can not be read counts as one with a text: a part of an answer that
        stays for a whole one is worse than one note too many.
        """
        after = 0
        while True:
            try:
                records = await self.read(item, after)
            except Exception:
                logger.warning("the events of a run are not readable", exc_info=True)
                return " "
            if not records:
                return ""
            for record in records:
                artifact = record.get("artifact") or {}
                if artifact.get("artifactId") == f"{task_id}:reply":
                    return " "
            after = int(records[-1]["event_seq"])

    def subscribe(self, item_id: str) -> Waiter:
        signal = Waiter()
        self._waiters.setdefault(item_id, set()).add(signal)
        return signal

    def unsubscribe(self, item_id: str, signal: Waiter) -> None:
        waiters = self._waiters.get(item_id)
        if waiters is not None:
            waiters.discard(signal)
            if not waiters:
                del self._waiters[item_id]


class A2AEventStream:
    """One reader's position in one task's events.

    ``batch`` returns the next committed events; ``wait`` blocks until a writer
    signals or the poll interval elapses. The stream is finished once it has
    returned the terminal event.

    A final event is delivered only once the WorkItem itself is terminal in the
    state the event names, so a client never sees ``completed`` on the stream
    while ``tasks/get`` still answers ``working``. The run writes its final
    event before it commits the result (the lease fence needs that order); the
    reader holds the event back until the commit lands. A final event the
    committed state contradicts (a failed commit that moved the run to
    ``failed``, or a cancellation that won) is never delivered.

    A consumer that has caught up and then falls more than ``buffer_events``
    behind the log is cut with ``A2AEventConsumerTooSlow``: no stream ever holds
    an unbounded backlog.
    """

    def __init__(
        self,
        log: A2AEventLog,
        lookup: Callable[[], Any],
        item_id: str,
        after_seq: int,
        buffer_events: int = _DEFAULT_BUFFER_EVENTS,
    ) -> None:
        self._log = log
        self._lookup = lookup
        self._item_id = item_id
        self._seq = after_seq
        self._buffer = max(1, buffer_events)
        self._caught_up = False
        self._signal = log.subscribe(item_id)
        self.finished = False

    async def batch(self) -> list[dict[str, Any]]:
        self._signal.reading()
        while True:
            item = await self._lookup()
            if item is None:
                raise A2AEventGap("the task is no longer available")
            committed = int(item["metadata"].get(EVENT_SEQ_KEY, 0))
            if self._caught_up and committed - self._seq > self._buffer:
                raise A2AEventConsumerTooSlow(
                    "the consumer fell behind the event log; resubscribe from the "
                    "last event_seq received"
                )
            records = await self._log.read(
                item, self._seq, min(_READ_BATCH, self._buffer)
            )
            terminal = terminal_state(item)
            delivered, held = self._deliverable(records, terminal)
            if self._seq >= committed or held:
                self._caught_up = True
            if delivered or held:
                return delivered
            if self._seq >= committed:
                if terminal is not None:
                    await self._finish_terminal(terminal)
                return []
            if not records:
                return []

    def _deliverable(
        self, records: list[dict[str, Any]], terminal: str | None
    ) -> tuple[list[dict[str, Any]], bool]:
        """The events to send now and whether a final event is held for the commit.

        The cursor moves past every event sent and every final event skipped.
        """
        out: list[dict[str, Any]] = []
        for record in records:
            if record["final"]:
                if terminal is None:
                    return out, True  # hold: the commit has not landed
                self._seq = int(record["event_seq"])
                if record["state"] != terminal:
                    continue  # superseded or contradicted by the committed state
                self.finished = True
                out.append(record)
                return out, False
            self._seq = int(record["event_seq"])
            out.append(record)
        return out, False

    async def _finish_terminal(self, terminal: str) -> None:
        """A terminal task with every event read must hold a matching final event."""
        for sequence in range(self._seq, max(0, self._seq - _READ_BATCH), -1):
            stored = await self._log.store.get(_key(self._item_id, sequence))
            if stored is None:
                break
            record = stored[0]
            if record.get("final") and record.get("state") == terminal:
                self.finished = True
                return
        raise A2AEventGap("the task is terminal without a matching terminal event")

    async def wait(self) -> None:
        await self._log.clock.wait(self._signal, _POLL_SECONDS)

    async def live(self) -> Mapping[str, Any] | None:
        """The next live frame; ``None`` when the log has to be read again."""
        await self.wait()
        return self._signal.take_live()

    def close(self) -> None:
        self._log.unsubscribe(self._item_id, self._signal)


class A2AEventStreams:
    """The streaming authority the Agent Card derives ``streaming`` from.

    ``resume_from_cursor`` opens a stream after the last ``event_seq`` the caller
    saw. A task that is absent or belongs to another caller answers ``None``.
    ``buffer_events`` is ``a2a.stream_buffer_events``: how far behind the log a
    caught-up consumer may fall before it is cut.
    """

    def __init__(
        self,
        log: A2AEventLog,
        authority: Any,
        *,
        buffer_events: int = _DEFAULT_BUFFER_EVENTS,
    ) -> None:
        self.log = log
        self._authority = authority
        self._buffer_events = buffer_events

    async def resume_from_cursor(
        self, task_id: str, after_seq: int = 0
    ) -> A2AEventStream | None:
        item = await self._authority.owned_item(task_id)
        if item is None:
            return None
        await self.log.read(item, after_seq, 0)  # refuse a cursor ahead of the log
        item_id = str(item["work_item_id"])
        return A2AEventStream(
            self.log,
            lambda: self._authority.owned_item(task_id),
            item_id,
            after_seq,
            self._buffer_events,
        )
