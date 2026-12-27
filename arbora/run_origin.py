"""Ephemeral host provenance for an awaited native agent tool call.

These objects are not delegation grants. They authorize only presentation of
an attended proposal under the unchanged admitted session.
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

from arbora.core.agent_names import EVERY_RUN_SCOPE
from arbora.security.actor_context import SessionUse
from arbora.security.session import GraphSession, resolve_session


class NativeCallOrigin:
    """Shared revocable state; copied contexts cannot extend its lifetime."""

    def __init__(self, session: GraphSession, agent_name: str, run_id: str) -> None:
        self.session = session
        self.agent_name = agent_name
        self.run_id = run_id
        self._parent: NativeCallOrigin | None = None
        self._closed = False
        self._lock = threading.RLock()
        self._callbacks: dict[
            object, tuple[asyncio.AbstractEventLoop, Callable[[], None]]
        ] = {}

    def is_live(self) -> bool:
        with self._lock:
            return not self._closed and (self._parent is None or self._parent.is_live())

    def subscribe_close(self, callback: Callable[[], None]) -> Callable[[], None]:
        loop = asyncio.get_running_loop()
        key = object()
        with self._lock:
            closed = self._closed
            if not closed:
                self._callbacks[key] = (loop, callback)
        if closed:
            self._notify(loop, callback)

        def unsubscribe() -> None:
            with self._lock:
                self._callbacks.pop(key, None)

        return unsubscribe

    @staticmethod
    def _notify(loop: asyncio.AbstractEventLoop, callback: Callable[[], None]) -> None:
        try:
            loop.call_soon_threadsafe(callback)
        except RuntimeError:
            # A stopped request loop has no executable proposal to withdraw.
            if not loop.is_closed():
                raise

    def close(self) -> None:
        with self._lock:
            self._closed = True
            callbacks = tuple(self._callbacks.values())
            self._callbacks.clear()
        for loop, callback in callbacks:
            self._notify(loop, callback)


_run: ContextVar[NativeCallOrigin | None] = ContextVar(
    "arbora_run_origin", default=None
)
_call: ContextVar[NativeCallOrigin | None] = ContextVar(
    "arbora_call_origin", default=None
)


#: Set while an agent run executes or calls a tool, whatever its session allows.
_agent: ContextVar[bool] = ContextVar("arbora_agent_run", default=False)
#: How a request of an agent run came; no client has this name.
AGENT_RUN = "agent run"


@contextmanager
def agent_run() -> Iterator[None]:
    token = _agent.set(True)
    try:
        yield
    finally:
        _agent.reset(token)


def in_agent_run() -> bool:
    """Whether an agent run executes here, whatever its session allows."""
    return _agent.get()


def acts_in_run(session: Any) -> bool:
    """Whether an agent run acts here, by the running task or by ``session`` itself.

    A session that does not say who uses it counts as one of a run (ARBORA-OPS-R918.80).
    """
    actor = getattr(session, "actor", None)
    used_by = getattr(actor, "used_by", SessionUse.UNKNOWN)
    return in_agent_run() or used_by is not SessionUse.REQUEST


def controls_every_run(session: Any) -> bool:
    """Whether the caller may stop, pause and resume runs of other people.

    An administrator may, by their own request. An agent of an administrator never may.
    """
    scopes: frozenset[str] = getattr(session, "scopes", frozenset())
    return EVERY_RUN_SCOPE in scopes and not acts_in_run(session)


def asked_over(session: Any) -> str:
    """How a request came: an agent run, or the client of the token; empty if unknown.

    It says how something was ASKED. How a decision came is a fact of the one request that
    decides (``RequestCaller.client``) and is never read from a session.
    """
    if in_agent_run():
        return AGENT_RUN
    return client_of_session(session)


def client_of_session(session: Any) -> str:
    """The client of the token that ``session`` was made from; empty if unknown."""
    return str(getattr(getattr(session, "actor", None), "asked_through", ""))


class RunOriginRegistry:
    """The live agent-run origins of one host; the host's ``runs`` field owns it."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._runs: set[NativeCallOrigin] = set()

    @contextmanager
    def agent_run_origin_scope(
        self, session: GraphSession, agent_name: str, run_id: str | None
    ) -> Iterator[None]:
        """Bind explicit host run identity; unsupported sessions carry no origin."""
        origin = None
        if run_id:
            try:
                admitted = resolve_session(session)
            except PermissionError:
                pass
            else:
                origin = NativeCallOrigin(admitted, agent_name, run_id)
        token = _run.set(origin)
        if origin is not None:
            with self._lock:
                self._runs.add(origin)
        try:
            with agent_run():
                yield
        finally:
            if origin is not None:
                origin.close()
                with self._lock:
                    self._runs.discard(origin)
            _run.reset(token)

    def revoke(self, session: GraphSession, run_id: str) -> None:
        """Withdraw same-owner run proposals after successful durable cancellation."""
        admitted = resolve_session(session)
        with self._lock:
            matches = [
                origin
                for origin in self._runs
                if origin.run_id == run_id
                and origin.session.tenant == admitted.tenant
                and origin.session.graph == admitted.graph
                and origin.session.actor.actor_id == admitted.actor.actor_id
            ]
        for origin in matches:
            origin.close()

    def __len__(self) -> int:
        with self._lock:
            return len(self._runs)


@contextmanager
def native_call_origin_scope(run_id: str) -> Iterator[None]:
    parent = _run.get()
    origin = None

    unsubscribe: Callable[[], None] | None = None

    if parent is not None and parent.run_id == run_id and parent.is_live():
        resolve_session(parent.session)
        origin = NativeCallOrigin(parent.session, parent.agent_name, run_id)
        origin._parent = parent
        unsubscribe = parent.subscribe_close(origin.close)
        if not parent.is_live():
            origin.close()
    token = _call.set(origin)
    try:
        with agent_run():
            yield
    finally:
        if origin is not None:
            origin.close()
        if unsubscribe is not None:
            unsubscribe()
        _call.reset(token)


def current_run_id() -> str:
    """The agent run that the current code belongs to, or empty."""
    origin = _run.get()
    return "" if origin is None else origin.run_id


def require_native_call_origin() -> NativeCallOrigin:
    origin = _call.get()
    parent = _run.get()
    if origin is None or parent is None or not origin.is_live() or not parent.is_live():
        raise PermissionError("live native agent call origin is unavailable")
    resolve_session(origin.session)
    return origin


def browser_request_origin_binding(session: GraphSession | None) -> str:
    """Bind journal replay to the live native run and unchanged session authority.

    Match GraphSession authority comparison: transaction handles and renewable
    credential lease objects are not authority identity and are never serialized.
    Only the digest leaves this boundary; no credential material is persisted.
    """
    import hashlib
    import json
    from dataclasses import fields

    origin = require_native_call_origin()
    if session is None:
        raise PermissionError("browser replay requires its admitted caller session")
    resolve_session(session)
    authority = {
        field.name: getattr(origin.session, field.name)
        for field in fields(origin.session)
        if field.name not in {"actor", "txn", "scopes", "run_operations"}
    }
    authority["scopes"] = sorted(origin.session.scopes)
    authority["run_operations"] = sorted(origin.session.run_operations)
    authority["actor"] = {
        field.name: getattr(origin.session.actor, field.name)
        for field in fields(origin.session.actor)
        if field.compare
    }
    material = {
        "session": authority,
        "agent_name": origin.agent_name,
        "run_id": origin.run_id,
    }
    return hashlib.sha256(
        json.dumps(
            material, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode()
    ).hexdigest()
