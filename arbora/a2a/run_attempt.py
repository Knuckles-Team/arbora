"""What one attempt of an agent run came to, and how its end is named (ARBORA-HOST-R038.11)."""

from __future__ import annotations

import logging
from typing import Any, NamedTuple

from scion_sdk.privacy import persistence_reference

from arbora.core.run_end import RunEnd, RunEnded
from arbora.work_items import RequestedOutcome

from . import run_waits

logger = logging.getLogger(__name__)


def _refusal_reason(failed: Exception) -> str | None:
    """The closed reason of a run that arbora refused; no text of any other failure."""
    from .agent_start import AgentStartRefused
    from .run_worker import RunWorkerRefused

    if isinstance(failed, AgentStartRefused | RunWorkerRefused | RunEnded):
        return failed.reason
    return None


def _state_of(failed: Exception) -> RequestedOutcome:
    """The state of a run without a result, from the closed list of its ends."""
    return failed.state if isinstance(failed, RunEnded) else "failed"


#: The failure of an attempt that is none: the run waits for the word of its person.
_PUT_ASIDE = "put aside"


class _Attempt(NamedTuple):
    """What one agent attempt produced: its outcome, refs, usage and reply."""

    outcome: RequestedOutcome
    result_ref: str | None
    error_ref: str | None
    usage: Any
    reply: str | None
    #: The closed reason of a run that arbora refused; the task shows it as its error.
    failure: str | None = None


def _attempt_without_result(exc: Exception, item_id: str, own: str) -> _Attempt:
    """The attempt of a run that failed, or that was put aside and has not ended."""
    if isinstance(exc, run_waits.RunPutAside):
        return _Attempt("failed", None, None, exc.usage, None, _PUT_ASIDE)
    from arbora.agent_runs import failed_run_usage

    kind = type(exc).__name__
    logger.warning("A2A run %s failed: %s: %s", item_id, kind, str(exc)[:300])
    return _Attempt(
        _state_of(exc),
        None,
        persistence_reference("error", kind, namespace="arbora-a2a"),
        failed_run_usage(exc, own),
        None,
        _refusal_reason(exc),
    )


def _refused_attempt(reason: str, usage: Any = None) -> _Attempt:
    """The failed attempt of a run whose person may not go on."""
    error = persistence_reference("error", reason, namespace="arbora-a2a")
    return _Attempt("failed", None, error, usage, None, reason)


def _loss_note(observer: Any) -> dict[str, bool]:
    """What the record says about an event of the run that was not stored."""
    from .event_log import EVENTS_LOST_KEY

    return {EVENTS_LOST_KEY: True} if getattr(observer, "lost", False) else {}


def _with_its_loss(observer: Any, attempt: _Attempt) -> _Attempt:
    """``attempt``, named by the event that was not stored when nothing else names it."""
    unnamed = attempt.outcome == "failed" and attempt.failure in (
        None,
        RunEnd.RUN_FAILED,
    )
    if unnamed and getattr(observer, "lost", False):
        return _refused_attempt(RunEnd.EVENTS_NOT_STORED, attempt.usage)
    return attempt


def _ended_attempt(reason: str, usage: Any = None) -> _Attempt:
    """The attempt of a run that had to stop: ``cancelled`` when its person asked for it."""
    from .run_worker import CANCELLED

    if reason == CANCELLED:
        return _Attempt("cancelled", None, None, usage, None)
    return _refused_attempt(reason, usage)
