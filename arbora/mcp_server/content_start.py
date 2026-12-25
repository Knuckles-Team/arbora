"""Arbora's own content loads after it serves, and nobody reads it half (ARBORA-HOST-R051.2).

The skills, prompts and ontologies of the installed packages take a second to read. Tools
do not need them, so arbora serves first. A request for a prompt, a resource or a skill
that arrives in this second waits. After a bound it is told that the content is loading.
It is never told that the item is unknown.

The content is built on a thread, on a server of its own. The first request that needs it
hands it over, inside the event loop that serves: no list changes while it is read.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from collections.abc import Callable, Mapping
from enum import StrEnum
from types import MappingProxyType
from typing import Any

from fastmcp import FastMCP
from fastmcp.server.middleware import Middleware
from fastmcp.skills.extension import SkillsExtension
from mcp.shared.exceptions import MCPError

from arbora.observability.boot_phases import boot_mark

__all__ = [
    "CONTENT_EDGES",
    "HEALTH_PROBE",
    "INITIAL",
    "TERMINALS",
    "WAIT_S",
    "ContentEvent",
    "ContentStart",
    "ContentState",
    "ContentTransitionRefused",
    "transition",
]

logger = logging.getLogger(__name__)

HEALTH_PROBE = "installed_content"
#: How long a request waits for the content before it is asked to come again.
WAIT_S = 20.0
_LOOK_EVERY_S = 0.05
#: The families of requests that read content.
_CONTENT = frozenset({"prompts", "resources", "skills", "completion"})
#: The range that JSON-RPC leaves to servers; both cases end without a change here.
_REFUSED = -32002


class ContentState(StrEnum):
    WAITING = "waiting"
    LOADING = "loading"
    LOADED = "loaded"
    SERVED = "served"
    FAILED = "failed"


class ContentEvent(StrEnum):
    BEGIN = "begin"
    BUILT = "built"
    HAND_OVER = "hand_over"
    BREAK = "break"


_S, _E = ContentState, ContentEvent
INITIAL = _S.WAITING
#: The files of an installation do not change under a process: a new start repairs it.
TERMINALS = (_S.SERVED, _S.FAILED)
CONTENT_EDGES: Mapping[tuple[ContentState, ContentEvent], ContentState] = (
    MappingProxyType(
        {
            (_S.WAITING, _E.BEGIN): _S.LOADING,
            (_S.LOADING, _E.BUILT): _S.LOADED,
            (_S.LOADING, _E.BREAK): _S.FAILED,
            (_S.LOADED, _E.HAND_OVER): _S.SERVED,
            (_S.LOADED, _E.BREAK): _S.FAILED,
        }
    )
)


class ContentTransitionRefused(RuntimeError):
    """An event that the state of the content does not accept; nothing changes."""

    code = "CONTENT_TRANSITION_ILLEGAL"

    def __init__(self, from_state: ContentState, event: ContentEvent) -> None:
        self.from_state, self.event = from_state, event
        super().__init__(
            f"{self.code}: machine={HEALTH_PROBE} from_state={from_state.value} "
            f"event={event.value}"
        )


def transition(current: ContentState, event: ContentEvent) -> ContentState:
    """The one function that decides a move of the content."""
    target = CONTENT_EDGES.get((current, event))
    if target is None:
        raise ContentTransitionRefused(current, event)
    return target


class ContentStart(Middleware):
    """The content of one server; :meth:`_fire` is the only writer of its state."""

    def __init__(
        self, mcp: Any, build: Callable[[Any], Any], wait_s: float = WAIT_S
    ) -> None:
        self._mcp, self._build, self._wait_s = mcp, build, wait_s
        self._state = INITIAL
        self._built: FastMCP[Any] | None = None
        #: The package whose content cannot be read, in ``failed``.
        self._package = ""
        self._lock = threading.Lock()

    @property
    def state(self) -> ContentState:
        return self._state

    def attach(self) -> ContentStart:
        """Stand before every request of the server, whose content comes later.

        The skills methods are announced when a client connects, so they are registered
        now; providers that bring them later would be refused.
        """
        self._mcp.add_extension(SkillsExtension())
        self._mcp.add_middleware(self)
        return self

    def _fire(self, event: ContentEvent) -> None:
        self._state = transition(self._state, event)

    def begin(self) -> None:
        """Start to load; a second call changes nothing."""
        with self._lock:
            if self._state is not INITIAL:
                return
            self._fire(_E.BEGIN)
        threading.Thread(target=self._load, name="arbora-content", daemon=True).start()

    def _load(self) -> None:
        built: FastMCP[Any] = FastMCP(HEALTH_PROBE)
        try:
            self._build(built)
        except Exception as fault:  # the health report names it too
            self._package = str(getattr(fault, "connector", ""))
            logger.exception(
                "the content of the installed package %s is not readable",
                self._package or "(not known)",
            )
            self._end(_E.BREAK)
        else:
            self._built = built
            self._end(_E.BUILT)
            boot_mark("content_loaded")

    def _end(self, event: ContentEvent) -> None:
        with self._lock:
            self._fire(event)

    async def on_request(self, context: Any, call_next: Any) -> Any:
        """Let a request for content through once all of the content is there."""
        family = str(context.method or "").partition("/")[0]
        if family in _CONTENT and self._state is not _S.SERVED:
            await self._served()
        return await call_next(context)

    async def _served(self) -> None:
        self.begin()
        # No thread waits for a request, so many of them hold up nothing else.
        give_up = time.monotonic() + self._wait_s
        while self._state is _S.LOADING and time.monotonic() < give_up:
            await asyncio.sleep(_LOOK_EVERY_S)
        self._hand_over()
        if self._state is _S.LOADING:
            raise MCPError(
                _REFUSED, "CONTENT_LOADING: arbora still loads it; ask again shortly"
            )
        if self._state is _S.FAILED:
            raise MCPError(
                _REFUSED,
                "CONTENT_NOT_LOADED: arbora cannot read the content of an installed "
                "package; the log and the health report name it",
            )

    def _hand_over(self) -> None:
        """Give the loaded content to the server, once, in the loop that serves."""
        with self._lock:
            if self._state is not _S.LOADED:
                return
            built, self._built = self._built, None
            try:
                for provider in built.providers if built else ():
                    self._mcp.add_provider(provider)
            except Exception:
                logger.exception("the loaded content cannot be served")
                self._fire(_E.BREAK)
            else:
                self._fire(_E.HAND_OVER)

    def probe(self, _session: object = None) -> dict[str, object]:
        """For the health report. It never gates: the tools need no content."""
        failed = self._state is _S.FAILED
        report: dict[str, object] = {
            "name": HEALTH_PROBE,
            "status": "degraded" if failed else "ok",
            "detail": {"state": self._state.value},
        }
        if failed:
            report["reason"] = "arbora cannot read the content of an installed package"
            report["detail"] = {"state": self._state.value, "package": self._package}
        return report
