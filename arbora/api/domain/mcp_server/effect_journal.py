"""The pipeline's durable effect owner, held by EG's served WorkItem methods.

A governed child call (``fleet.call``) must be reserved durably before it is
dispatched, at most once per idempotency key, and its outcome must be
replayable. EG owns that state: one effect is one EG WorkItem.

* ``reserve`` submits the WorkItem (``SubmitWorkItem``) under a key-derived
  identity whose command digest is the request binding, then leases it
  (``ClaimWorkItem``). A fresh lease is the only acquisition. A replay with a
  different binding is EG's idempotency conflict. A terminal item replays its
  stored outcome; any other existing item is pending and never reacquired.
* ``release`` gives an entry back whose call has not begun, and the next ``reserve`` of the
  same call takes it up again.
* ``take_over`` acquires a pending entry whose attempt ended before it used its plan.
* ``complete`` stores the outcome on the leased item (``CasWorkItemMetadata``)
  and commits the terminal result under the lease fence
  (``CommitWorkItemResult``).

The item allows one attempt and is leased for a day, so EG never retries a
started effect. Arbora keeps no local copy.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import secrets
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import replace
from typing import Any, cast
from weakref import WeakValueDictionary

from arbora.api.invoke.attempts import ATTEMPT_MS, USE_S
from arbora.api.invoke.audit import EffectReservation, EffectRow, ReservationState
from arbora.api.invoke.open_calls import (
    CALL,
    EFFECT_KIND,
    Called,
    CallEvent,
    OpenCall,
    asked_fields,
    next_state,
)
from arbora.security.anonymous import client_scope
from arbora.security.operation_result import OpError, OpResult

__all__ = ["EFFECT_KIND", "EgEffectJournal", "effect_work_item_id"]

_LEASE_MS = 24 * 60 * 60 * 1000
#: The lease of an entry whose call has not begun; empty while somebody holds the entry.
_RELEASED = "released"
#: Who holds the lease of the entry, and the process of a later attempt with a number.
_WORKER, _ATTEMPT = "worker", "attempt"
#: The number of an item's first lease. An entry has one lease for its whole life, and
#: the engine compares it, so a wrong number here would only leave the entry taken.
_FIRST_LEASE = 1
_LEASED = ("leased", "running")
_TERMINAL = frozenset({"succeeded", "failed", "cancelled", "dead_letter"})


def _sha256(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def effect_work_item_id(key: str) -> str:
    """The EG WorkItem id of the effect reserved under ``key``."""
    return f"arbora-effect-{_sha256(key)[:48]}"


def _encode_outcome(outcome: OpResult | OpError) -> dict[str, Any]:
    if isinstance(outcome, OpResult):
        return {
            "type": "result",
            "value": outcome.value,
            "code": outcome.code,
            "details": dict(outcome.details),
        }
    return {
        "type": "error",
        "code": outcome.code,
        "details": dict(outcome.details),
        "source": outcome.source,
    }


def _decode_outcome(stored: Any) -> OpResult | OpError | None:
    if not isinstance(stored, str):
        return None
    data = json.loads(stored)
    if data.get("type") == "result":
        return OpResult(data.get("value"), data.get("code", "OK"), data["details"])
    if data.get("type") == "error":
        return OpError(data["code"], data["details"], data.get("source", "arbora"))
    return None


def _ended(item: Mapping[str, Any]) -> OpResult | OpError | None:
    """The stored outcome of an effect that is over, else ``None``."""
    if str(item.get("status")) not in _TERMINAL:
        return None
    return _decode_outcome((item.get("metadata") or {}).get("outcome"))


def _event_of(outcome: OpResult | OpError) -> CallEvent:
    """Only the connector says that it ran nothing, so a person looks before a repeat."""
    lost = outcome.code == "CHILD_NOT_EXECUTED"
    return CallEvent.LOSE if lost else CallEvent.ANSWER


def _moved(metadata: Mapping[str, str], event: CallEvent) -> dict[str, str]:
    if CALL not in metadata:
        return {}
    return {CALL: next_state(OpenCall(metadata[CALL]), event).value}


def request_context(claims: Mapping[str, Any], client: Any, key: str) -> dict[str, Any]:
    """The WorkItem's typed request context, from the admitted service provenance."""
    now_ms = int(time.time() * 1000)
    graph = getattr(client, "graph_name", None) or getattr(client, "_graph_name", "")
    return {
        "schema_version": "2",
        "agent_id": str(claims["agent_id"]),
        "subject_id": str(claims["principal"]),
        "tenant_id": str(claims["tenant"]),
        "audience": str(claims["audience"]),
        "policy_version": str(claims["policy_version"]),
        "scopes": list(claims.get("scopes") or ()),
        "graph": str(graph),
        "authentication_method": "none"
        if claims.get("auth_mode") == "none"
        else "oidc",
        "issued_at_ms": now_ms,
        "expires_at_ms": now_ms + _LEASE_MS,
        "request_id": f"arbora-effect:{_sha256(key)[:32]}",
        "trace_id": _sha256(key)[:32],
        "placement_epoch": None,
    }


def _taken(item_id: str, item: Mapping[str, Any]) -> EffectReservation:
    """The entry of somebody else: it has its answer, or nobody knows it yet."""
    outcome = _ended(item)
    if outcome is not None:
        return EffectReservation(item_id, ReservationState.COMPLETED, outcome)
    return EffectReservation(item_id, ReservationState.PENDING)


class EgEffectJournal:
    """``EffectJournal`` over EG WorkItems, under the Arbora service authority."""

    def __init__(
        self,
        client: Callable[[], Awaitable[Any]],
        *,
        claims: Callable[[], Mapping[str, Any]],
        connector_of: Callable[[str], str] = lambda _server: "",
    ) -> None:
        self._client = client
        #: Which connector stands behind a server name, empty when it is not known.
        self._connector_of = connector_of
        self._claims = claims
        self._worker = f"arbora-effects-{secrets.token_hex(8)}"
        #: The task of the last attempt that this process made at an entry. It ends with
        #: the task, also with one that is stopped in the middle.
        self._tasks: WeakValueDictionary[str, asyncio.Task[Any]] = WeakValueDictionary()

    async def _items(self) -> tuple[Any, Mapping[str, Any]]:
        client = await self._client()
        return client, self._claims()

    async def reserve(
        self, key: str, binding: str, asked: Called | None = None
    ) -> EffectReservation:
        return await self._attempt(key, self._reserved(key, binding, asked))

    async def _attempt(
        self, key: str, asked: Awaitable[EffectReservation]
    ) -> EffectReservation:
        """Ask for the entry as the running task, with the end of its attempt.

        The task is known before the engine answers. A second request that comes
        meanwhile then finds a living attempt, and not an entry that nobody holds.
        """
        item_id = effect_work_item_id(key)
        task = cast("asyncio.Task[Any]", asyncio.current_task())
        use_by = asyncio.get_running_loop().time() + USE_S
        before = self._tasks.get(item_id)
        if not self._runs_here(item_id):
            self._tasks[item_id] = task
        acquired = False
        try:
            found = await asked
            acquired = found.state == ReservationState.ACQUIRED
        finally:
            self._settle(item_id, task, before, acquired)
        return replace(found, use_by=use_by) if acquired else found

    def _settle(
        self,
        item_id: str,
        task: asyncio.Task[Any],
        before: asyncio.Task[Any] | None,
        acquired: bool,
    ) -> None:
        """Keep the task that has the entry; one that did not get it holds nothing."""
        if acquired:
            self._tasks[item_id] = task
        elif before is not task and self._tasks.get(item_id) is task:
            del self._tasks[item_id]

    def _runs_here(self, item_id: str) -> bool:
        """Whether another task of this process is still at its attempt.

        A task that asks again has left its own earlier attempt.
        """
        task = self._tasks.get(item_id)
        return task not in (None, asyncio.current_task()) and not task.done()

    async def _reserved(
        self, key: str, binding: str, asked: Called | None
    ) -> EffectReservation:
        client, claims = await self._items()
        tenant = str(claims["tenant"])
        item_id = effect_work_item_id(key)
        fields = asked_fields(asked, self._connector_of)
        written = {"binding": binding, _WORKER: self._worker, **fields}
        with client_scope(client, dict(claims)):
            try:
                submitted = await self._submit(client, claims, item_id, key, written)
            except Exception as exc:
                # A replayed submit is a new envelope for the same key: EG
                # refuses it as an idempotency conflict. The stored item, not
                # the refusal, decides the reservation.
                if "IDEMPOTENCY_CONFLICT" not in str(exc.args[0] if exc.args else ""):
                    raise
                return await self._existing(client, tenant, item_id, binding)
            if submitted.get("created"):
                return await self._acquire(client, tenant, item_id, written)
            return await self._existing(client, tenant, item_id, binding)

    async def _submit(
        self,
        client: Any,
        claims: Mapping[str, Any],
        item_id: str,
        key: str,
        written: Mapping[str, str],
    ) -> Any:
        binding = written["binding"]
        return await client.work_items.submit(
            {
                "schema_version": "1",
                "context": request_context(claims, client, key),
                "work_item_id": item_id,
                "idempotency_key": f"arbora-effect:{_sha256(key)}",
                "command_digest": _sha256(binding),
                "kind": EFFECT_KIND,
                "priority": 0,
                "depends_on": [],
                # The binding digest carries the operation, arguments,
                # caller authority and registry digest of the effect.
                "input_ref": f"arbora-effect-binding:{_sha256(binding)}",
                "policy_digest": _sha256(str(claims["policy_version"])),
                "catalog_digest": _sha256(binding),
                "model_digest": "none",
                "max_attempts": 1,
                "deadline_unix": None,
                "metadata": dict(written),
                "provenance_refs": [],
                "max_tenant_in_flight": 4096,
            }
        )

    async def _acquire(
        self, client: Any, tenant: str, item_id: str, written: Mapping[str, str]
    ) -> EffectReservation:
        answer = await client.work_items.claim(
            {
                "schema_version": "1",
                "tenant_ref": tenant,
                "work_item_id": item_id,
                "queue_ref": None,
                "resource_class": None,
                "fairness_group": None,
                "worker_ref": self._worker,
                "now_ms": int(time.time() * 1000),
                "lease_ms": _LEASE_MS,
                "max_tenant_in_flight": 4096,
            }
        )
        if not answer.get("claimed"):
            return EffectReservation(item_id, ReservationState.PENDING)
        reference = json.dumps(
            {
                "tenant": tenant,
                "work_item_id": item_id,
                "worker_id": str(answer.get("lease_holder_ref", self._worker)),
                "lease_epoch": int(answer.get("lease_epoch", 0)),
                "fencing_token": int(answer.get("fencing_token", 0)),
                "metadata": dict(written),
            },
            sort_keys=True,
        )
        return EffectReservation(reference, ReservationState.ACQUIRED)

    async def _existing(
        self, client: Any, tenant: str, item_id: str, binding: str
    ) -> EffectReservation:
        item = await client.work_items.get(tenant=tenant, work_item_id=item_id)
        metadata = (item or {}).get("metadata") or {}
        if not item or metadata.get("binding") != binding:
            return EffectReservation(item_id, ReservationState.CONFLICT)
        if metadata.get(_RELEASED):
            return await self._take_up(client, item_id, metadata)
        return _taken(item_id, item)

    async def _take_up(
        self, client: Any, item_id: str, metadata: Mapping[str, str]
    ) -> EffectReservation:
        """Acquire an entry that was given back; the engine lets only one caller do it."""
        fence = {**json.loads(metadata[_RELEASED]), "metadata": dict(metadata)}
        changes = {
            _RELEASED: "",
            _ATTEMPT: self._new_attempt(),
            **_moved(metadata, CallEvent.TAKE_UP),
        }
        if not await self._stored(client, fence, changes):
            return EffectReservation(item_id, ReservationState.PENDING)
        fence["metadata"] = {**metadata, **changes}
        reference = json.dumps(fence, sort_keys=True)
        return EffectReservation(reference, ReservationState.ACQUIRED, again=True)

    async def take_over(self, key: str, binding: str) -> EffectReservation:
        return await self._attempt(key, self._taken_over(key, binding))

    async def _taken_over(self, key: str, binding: str) -> EffectReservation:
        client, claims = await self._items()
        tenant, item_id = str(claims["tenant"]), effect_work_item_id(key)
        with client_scope(client, dict(claims)):
            found = await self._existing(client, tenant, item_id, binding)
            if found.state == ReservationState.PENDING:
                found = await self._left_over(client, tenant, item_id)
        return found

    async def _left_over(
        self, client: Any, tenant: str, item_id: str
    ) -> EffectReservation:
        """Acquire the entry of an attempt that is over; the engine lets one caller do it."""
        pending = EffectReservation(item_id, ReservationState.PENDING)
        item = await client.work_items.get(tenant=tenant, work_item_id=item_id)
        metadata = dict(item["metadata"])
        if self._still_tried(item_id, item) or not metadata.get(_WORKER):
            return pending
        if str(item["status"]) not in _LEASED:  # it ended before it had a lease
            return await self._acquire(client, tenant, item_id, metadata)
        fence = {
            "tenant": tenant,
            "work_item_id": item_id,
            "worker_id": metadata[_WORKER],
            "lease_epoch": _FIRST_LEASE,
            "fencing_token": _FIRST_LEASE,
            "metadata": metadata,
        }
        changes = {
            _ATTEMPT: self._new_attempt(),
            **_moved(metadata, CallEvent.TAKE_OVER),
        }
        if not await self._stored(client, fence, changes):
            return pending
        fence["metadata"] = {**metadata, **changes}
        reference = json.dumps(fence, sort_keys=True)
        return EffectReservation(reference, ReservationState.ACQUIRED, again=True)

    def _new_attempt(self) -> str:
        """Never the same twice, so of two callers the engine lets only one change it."""
        return f"{self._worker}/{secrets.token_hex(8)}"

    def _still_tried(self, item_id: str, item: Mapping[str, Any]) -> bool:
        """Whether an attempt may still run, here or in another process."""
        if self._runs_here(item_id):
            return True
        metadata = item["metadata"]
        by = str(metadata.get(_ATTEMPT) or metadata.get(_WORKER))
        ours = by.partition("/")[0] == self._worker
        age = int(time.time() * 1000) - int(item["updated_at_ms"])
        return not ours and age < ATTEMPT_MS

    async def look(self, key: str) -> EffectRow | None:
        client, claims = await self._items()
        with client_scope(client, dict(claims)):
            item = await client.work_items.get(
                tenant=str(claims["tenant"]), work_item_id=effect_work_item_id(key)
            )
        if not item:
            return None
        return EffectRow(int(item["updated_at_ms"]), _ended(item))

    async def _write(
        self, client: Any, fence: Mapping[str, Any], changes: Mapping[str, str]
    ) -> None:
        if not await self._stored(client, fence, changes):
            raise RuntimeError("EG did not store the effect outcome")

    async def _stored(
        self, client: Any, fence: Mapping[str, Any], changes: Mapping[str, str]
    ) -> bool:
        """The engine compares: this lease holds, and nobody changed the item meanwhile."""
        metadata = fence["metadata"]
        stored = await client.work_items.cas_metadata(
            tenant=fence["tenant"],
            work_item_id=fence["work_item_id"],
            expected_status=list(_LEASED),
            now_ms=int(time.time() * 1000),
            expected_lease={
                "worker_ref": fence["worker_id"],
                "lease_epoch": fence["lease_epoch"],
                "fencing_token": fence["fencing_token"],
            },
            expected_metadata=metadata,
            set_metadata={**metadata, **changes},
        )
        return bool(stored.get("outcome") == "applied")

    async def release(self, reference: str) -> None:
        fence = json.loads(reference)
        metadata = fence["metadata"]
        lease = {name: value for name, value in fence.items() if name != "metadata"}
        given = {_RELEASED: json.dumps(lease, sort_keys=True)}
        client, claims = await self._items()
        with client_scope(client, dict(claims)):
            moved = _moved(metadata, CallEvent.RELEASE)
            await self._write(client, fence, {**given, **moved})

    async def lose(self, reference: str) -> None:
        fence = json.loads(reference)
        moved = _moved(fence["metadata"], CallEvent.LOSE)
        if not moved:
            return
        client, claims = await self._items()
        with client_scope(client, dict(claims)):
            await self._write(client, fence, moved)

    async def complete(self, reference: str, outcome: OpResult | OpError) -> None:
        fence = json.loads(reference)
        client, claims = await self._items()
        now_ms = int(time.time() * 1000)
        said = json.dumps(_encode_outcome(outcome), sort_keys=True)
        with client_scope(client, dict(claims)):
            moved = _moved(fence["metadata"], _event_of(outcome))
            await self._write(client, fence, {"outcome": said, **moved})
            del fence["metadata"]
            terminal = "succeeded" if isinstance(outcome, OpResult) else "failed"
            committed = await client.work_items.commit_result(
                idempotency_key=f"arbora-effect-commit:{fence['work_item_id']}",
                outcome=terminal,
                now_ms=now_ms,
                **fence,
            )
            if str(committed.get("outcome")) != terminal:
                raise RuntimeError("EG did not commit the effect outcome")
