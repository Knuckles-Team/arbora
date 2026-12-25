"""Process binding for the one multiplexer actually served by Arbora.

The FastMCP transport and WebUI ASGI co-service run on different event loops.
Child sessions, refresh probes, and the immutable catalog swap all belong to
FastMCP's serving loop. This module provides one async-only command path into
that loop: callers await a concurrent future; they never synchronously wait on
another loop and never construct a detached multiplexer or catalog cache.

CONCEPT:MERISTEM-ECO.multiplexer.tool-gateway-catalog
"""

from __future__ import annotations

import asyncio
import contextvars
import logging
from collections.abc import AsyncIterator, Awaitable, Callable, Coroutine, Mapping
from concurrent.futures import Future
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any, TypeVar

from fastmcp.server.extensions import ServerExtension

from arbora.fleet.multiplexer import MCPMultiplexer

logger = logging.getLogger(__name__)

__all__ = [
    "apply_where_served",
    "ServedMultiplexerBindingError",
    "ServedMultiplexerLoopExtension",
    "bind_served_multiplexer",
    "claim_served_multiplexer_loop",
    "get_served_multiplexer",
    "run_on_served_multiplexer",
    "run_where_served",
]

_T = TypeVar("_T")


class ServedMultiplexerBindingError(RuntimeError):
    """The serving authority or its owner loop is unavailable."""


class ServedMultiplexerLoopExtension(ServerExtension):
    """Claim the served multiplexer loop as part of FastMCP startup."""

    identifier = "arbora/fleet-loop"

    def __init__(self, multiplexer: MCPMultiplexer) -> None:
        self._multiplexer = multiplexer

    @asynccontextmanager
    async def lifespan(self) -> AsyncIterator[None]:
        claim_served_multiplexer_loop(self._multiplexer)
        yield


@dataclass(slots=True)
class _ServedMultiplexer:
    multiplexer: MCPMultiplexer
    owner_loop: asyncio.AbstractEventLoop | None = None

    def claim_running_loop(self) -> None:
        """Bind once to the loop currently executing a served MCP request."""
        loop = asyncio.get_running_loop()
        if self.owner_loop is not None and self.owner_loop is not loop:
            raise ServedMultiplexerBindingError(
                "served MCP catalog authority is already owned by another event loop"
            )
        self.owner_loop = loop

    async def run(
        self, operation: Callable[[MCPMultiplexer], Coroutine[object, object, _T]]
    ) -> _T:
        """Run ``operation`` on the owner loop without synchronously bridging."""
        owner = self.owner_loop
        if owner is None or owner.is_closed() or not owner.is_running():
            raise ServedMultiplexerBindingError(
                "served MCP catalog event loop is not available"
            )
        if asyncio.get_running_loop() is owner:
            return await operation(self.multiplexer)

        completion: Future[_T] = Future()
        caller_context = contextvars.copy_context()

        def submit() -> None:
            if completion.cancelled():
                return
            task: asyncio.Task[_T] = owner.create_task(
                operation(self.multiplexer), context=caller_context
            )

            def complete(done: asyncio.Task[_T]) -> None:
                if completion.cancelled():
                    return
                try:
                    completion.set_result(done.result())
                except BaseException as exc:
                    logger.debug("complete failed", exc_info=True)
                    completion.set_exception(exc)

            task.add_done_callback(complete)

        owner.call_soon_threadsafe(submit, context=caller_context)
        return await asyncio.wrap_future(completion)


_served: _ServedMultiplexer | None = None


def _require_served() -> _ServedMultiplexer:
    if _served is None:
        raise ServedMultiplexerBindingError("served MCP catalog authority is not bound")
    return _served


def _assert_same_multiplexer(
    binding: _ServedMultiplexer, multiplexer: MCPMultiplexer
) -> None:
    if binding.multiplexer is not multiplexer:
        raise ServedMultiplexerBindingError(
            "a different MCP catalog authority is already bound"
        )


def bind_served_multiplexer(multiplexer: MCPMultiplexer) -> None:
    """Bind exactly one process-local served authority, idempotently."""
    global _served
    if _served is None:
        _served = _ServedMultiplexer(multiplexer)
        return
    _assert_same_multiplexer(_served, multiplexer)


def claim_served_multiplexer_loop(multiplexer: MCPMultiplexer) -> None:
    """Claim the current served request loop for the bound multiplexer."""
    binding = _require_served()
    _assert_same_multiplexer(binding, multiplexer)
    binding.claim_running_loop()


async def get_served_multiplexer() -> MCPMultiplexer:
    """Return the raw authority only while executing on its owner loop."""
    binding = _require_served()
    if binding.owner_loop is not asyncio.get_running_loop():
        raise ServedMultiplexerBindingError(
            "raw served MCP catalog access is restricted to its owner loop"
        )
    return binding.multiplexer


async def run_on_served_multiplexer[T](
    operation: Callable[[MCPMultiplexer], Coroutine[object, object, T]],
) -> T:
    """Submit one async operation to the exact served multiplexer instance."""
    return await _require_served().run(operation)


async def run_where_served[T](operation: Callable[[], Awaitable[T]]) -> T:
    """Run a step on the loop that serves, because the mounted connections live there.

    Before arbora serves no connection is mounted, so the step runs where it was asked for.
    A loop that has ended is no such case: the step fails and is not run elsewhere.
    """
    if _served is None or _served.owner_loop is None:
        return await operation()

    async def step(_multiplexer: MCPMultiplexer) -> T:
        return await operation()

    return await _served.run(step)


async def apply_where_served(
    multiplexer: Any, name: str, config: Mapping[str, Any] | None
) -> bool:
    """Replace or remove a server on the loop that holds its connection."""
    return bool(
        await run_where_served(lambda: multiplexer.apply_registration(name, config))
    )


def _reset_served_multiplexer_for_tests() -> None:
    """Test-only reset for independent application compositions."""
    global _served
    _served = None
