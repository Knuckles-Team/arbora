"""Shake hands with every configured server at once, off the boot path (ARBORA-FLEET-R101.22).

The start needs no engine: it reads the fleet file, asks each server what it serves and
puts the answers where the catalog reads them. A server that is slow or does not answer
holds up no other one; it is tried again with a longer limit until it answers.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from typing import Any

from arbora.access.shipped_publications import bind_configured_servers
from arbora.fleet.configured_fleet import (
    ConfiguredView,
    configured_registrations,
    is_configured,
)
from arbora.fleet.server_registry import install_registry_view
from arbora.observability.boot_phases import boot_mark
from arbora.security.error_surface import carry_errors

__all__ = ["FleetStart", "install_configured_fleet", "start_configured_fleet"]

logger = logging.getLogger(__name__)

#: How many handshakes run at the same time.
WIDTH = 32
#: How long the first try of one server may take, and each later one. A dead address
#: refuses at once; the limit is for a server that accepts and then says nothing.
FIRST_LIMIT_S = 10.0
LATER_LIMIT_S = 60.0
#: The waits between two tries of a server that did not answer.
PAUSE_S = 1.0
LAST_PAUSE_S = 300.0


class FleetStart:
    """The handshakes of one start: every server on its own, a bounded number at once."""

    def __init__(self, multiplexer: Any, *, width: int = WIDTH) -> None:
        self._mux = multiplexer
        self._slots = asyncio.Semaphore(width)
        self._stopped = asyncio.Event()
        self._loop: asyncio.AbstractEventLoop | None = None
        #: Set once every server was asked; heavy start-up work waits for it.
        self.asked = threading.Event()

    def stop(self) -> None:
        """End the handshakes; safe from another thread."""
        if self._loop is not None and not self._loop.is_closed():
            self._loop.call_soon_threadsafe(self._stopped.set)

    async def _answers(self, name: str, limit_s: float) -> bool:
        # A kept failure would be returned instead of a new try.
        self._mux._probe_cache.pop(name, None)
        async with self._slots:
            info = await self._mux.probe_server(name, timeout=limit_s)
        return not info.get("error")

    async def _again(self, name: str) -> None:
        """Try one server until it answers, is no longer served, or arbora stops."""
        pause_s = PAUSE_S
        while (
            not await self._stops_within(pause_s) and name in self._mux.load_catalog()
        ):
            if await self._answers(name, LATER_LIMIT_S):
                logger.info("the configured server %s answered", name)
                return
            pause_s = min(pause_s * 2, LAST_PAUSE_S)

    async def _stops_within(self, seconds: float) -> bool:
        try:
            await asyncio.wait_for(self._stopped.wait(), seconds)
        except TimeoutError:
            return False
        return True

    async def _first(self, name: str) -> str | None:
        """The first try; the name when a later one is needed."""
        try:
            return None if await self._answers(name, FIRST_LIMIT_S) else name
        except Exception:  # one server never ends the start of the others
            logger.warning("the handshake with %s failed", name, exc_info=True)
            return name

    async def run(self) -> None:
        """Ask every configured server at once; then only those that did not answer."""
        self._loop = asyncio.get_running_loop()
        names, began = list(self._mux.load_catalog()), time.monotonic()
        async with asyncio.TaskGroup() as tries:

            async def serve(name: str) -> str | None:
                missing = await self._first(name)
                if missing:
                    tries.create_task(self._again(name))
                return missing

            asked = [tries.create_task(serve(name)) for name in names]
            left = [name for name in await asyncio.gather(*asked) if name]
            self.asked.set()
            boot_mark("fleet_asked")
            logger.log(
                logging.WARNING if left else logging.INFO,
                "%d of %d configured servers answered after %.1f s; tried again: %s",
                len(names) - len(left),
                len(names),
                time.monotonic() - began,
                ", ".join(left) or "none",
            )

    def start(self) -> None:
        def run() -> None:
            try:
                asyncio.run(self.run())
            except Exception:  # serving outlives the start
                logger.exception("the handshakes of the configured servers stopped")
            finally:
                self.asked.set()

        threading.Thread(
            target=carry_errors(run), name="fleet-start", daemon=True
        ).start()


def install_configured_fleet(multiplexer: Any) -> ConfiguredView:
    """Make the fleet file the registry view and the running catalog, with no engine."""
    from arbora.core.settings import mcp_config_path

    fault = ""
    try:
        configured = configured_registrations(
            mcp_config_path(), multiplexer.fleet.config.mcp_http_allowed_private_hosts
        )
    except (OSError, ValueError) as exc:
        logger.error("the fleet file is not readable: %s", exc, exc_info=True)
        configured, fault = {}, type(exc).__name__
    view = ConfiguredView(configured)
    if fault:
        view.faults["fleet_file"] = fault
    install_registry_view(view)
    bind_configured_servers(is_configured)
    multiplexer.install_registered()
    return view


def start_configured_fleet(multiplexer: Any) -> FleetStart:
    """Serve the configured servers from now on; the handshakes run on a thread."""
    install_configured_fleet(multiplexer)
    start = FleetStart(multiplexer)
    start.start()
    return start
