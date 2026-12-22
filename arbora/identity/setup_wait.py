"""``arbora-identity setup --wait``: the setup as a step of the installation (ARBORA-IDENTITY-R056).

An installation starts the command beside arbora. Arbora owns the engine, so the command
waits until arbora answers; it never starts an engine itself. It repeats while something is
away and ends with the first real answer, which may be a refusal.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from urllib.parse import urlsplit

import httpx

from .setup_record import write_state

__all__ = ["LONGEST_WAIT_S", "until_done"]

logger = logging.getLogger(__name__)

#: How long the command waits altogether; a large store takes long to open.
LONGEST_WAIT_S = 7200.0
_FIRST_PAUSE_S = 2.0
_LONGEST_PAUSE_S = 60.0
_UNAVAILABLE = 3


def _answers(url: str) -> bool:
    try:
        return httpx.get(url, headers={"Host": "localhost"}, timeout=5).is_success
    except httpx.HTTPError:
        return False


def until_done(
    url: str,
    run: Callable[[], int],
    *,
    answers: Callable[[str], bool] = _answers,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    """Run once arbora answers at ``url``; again after a pause while something is away."""
    if urlsplit(url).hostname not in ("127.0.0.1", "localhost", "::1"):
        raise ValueError("--wait takes the health address of arbora on this host")
    write_state("running")
    ends, pause = clock() + LONGEST_WAIT_S, _FIRST_PAUSE_S
    while clock() < ends:
        if answers(url) and (code := _try(run)) != _UNAVAILABLE:
            return code
        sleep(pause)
        pause = min(pause * 2, _LONGEST_PAUSE_S)
    write_state("failed", "SETUP_TIMED_OUT")
    return _UNAVAILABLE


def _try(run: Callable[[], int]) -> int:
    try:
        return run()
    except Exception as error:
        # The provider or the engine went away in the middle; every step may run again.
        logger.warning("the setup did not finish (%s)", type(error).__name__)
        logger.debug("the setup did not finish", exc_info=True)
        return _UNAVAILABLE
