"""Debug timing of the start-up phases, so a slow boot names the phase that grew."""

from __future__ import annotations

import logging
import time
from collections.abc import Iterator
from contextlib import contextmanager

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


__all__ = ["boot_phase"]
