"""Debug timing of the start-up phases, so a slow boot names the phase that grew."""

from __future__ import annotations

import logging
import os
import time
from collections.abc import Iterator
from contextlib import contextmanager
from functools import cache

_logger = logging.getLogger("arbora.boot.phase")


@contextmanager
def boot_phase(name: str, **labels: str) -> Iterator[None]:
    """Log how long the enclosed start-up phase took, at debug level.

    The line is written whether the phase succeeds or raises, so a phase that
    times out still reports where the time went.
    """
    started = time.monotonic()
    try:
        yield
    finally:
        _logger.debug(
            "boot phase %s took %.3f s%s",
            name,
            time.monotonic() - started,
            "".join(f" {key}={value}" for key, value in labels.items()),
        )


def process_age_s() -> float:
    """Seconds since this process started, or 0.0 where the platform does not say."""
    began = _process_began(os.getpid())
    return 0.0 if began is None else max(0.0, time.monotonic() - began)


@cache
def _process_began(_pid: int) -> float | None:
    """The start of the process ``_pid``, this one, on the monotonic clock."""
    try:
        with open("/proc/self/stat", encoding="ascii") as stat:
            ticks = int(stat.read().rsplit(")", 1)[1].split()[19])
        with open("/proc/uptime", encoding="ascii") as uptime:
            booted = float(uptime.read().split()[0])
        return time.monotonic() - booted + ticks / os.sysconf("SC_CLK_TCK")
    except (OSError, ValueError, IndexError):
        return None


def boot_mark(name: str) -> None:
    """Log a named point of the start-up as seconds since the process started.

    The difference of two marks is the time between them, so a path that holds
    no single block to wrap (imports, a long composition function) still shows
    which stretch grew.
    """
    _logger.debug("boot mark %s at %.3f s since process start", name, process_age_s())


__all__ = ["boot_mark", "boot_phase", "process_age_s"]
