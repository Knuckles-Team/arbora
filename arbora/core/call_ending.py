"""How a call of an agent run ended, read from its answer (ARBORA-OPS-R916.2).

One closed list for the record of a run. Only :attr:`CallEnding.OK` is a call that was
done and answered. The answer is the envelope that every door of arbora gives, and its ``source`` says
who refused: ``arbora`` before anything left, or the connector or the engine afterwards.
"""

from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum
from types import MappingProxyType
from typing import Any

__all__ = ["CallEnding", "ending_of"]


class CallEnding(StrEnum):
    """The end of one call."""

    OK = "ok"
    #: A person has to decide first, and nothing was done.
    ASKED = "asked"
    #: The call has to come again with its plan, and nothing was done.
    PLANNED = "planned"
    #: The limits of the run do not cover the call.
    BEYOND_LIMITS = "beyond_limits"
    #: A person said no.
    DENIED = "denied"
    #: Arbora refused the call for any other reason, and nothing was done.
    REFUSED = "refused"
    #: Arbora accepted the call, and it could not leave.
    NOT_SENT = "not_sent"
    #: The connector or the engine got the call and answered with an error.
    FAILED = "failed"
    #: The call was done, and arbora kept its answer back.
    WITHHELD = "withheld"
    #: The call left, or it can have left, and nobody knows whether it was done.
    UNKNOWN = "unknown"


_BY_CODE: Mapping[str, CallEnding] = MappingProxyType(
    {
        "RUN_LIMIT_EXCEEDED": CallEnding.BEYOND_LIMITS,
        "RUN_LIMIT_NOT_ENFORCED": CallEnding.BEYOND_LIMITS,
        "APPROVAL_DENIED": CallEnding.DENIED,
        "USECASE_APPROVAL_DENIED": CallEnding.DENIED,
        "INDETERMINATE": CallEnding.UNKNOWN,
        "EFFECT_UNCERTAIN": CallEnding.UNKNOWN,
        "TIMEOUT": CallEnding.UNKNOWN,
        "INTERNAL": CallEnding.UNKNOWN,
        "UPSTREAM_FAILED": CallEnding.FAILED,
        # Arbora asks for these before the call, also when it speaks for a connector.
        "CONFIRMATION_REQUIRED": CallEnding.PLANNED,
        "UNKNOWN_TOOL": CallEnding.REFUSED,
    }
)
#: The refusals that say: a person has to decide first.
_ASKS = frozenset({"APPROVAL_REQUIRED", "CONFIRMATION_REQUIRED"})
#: The reasons of a call that arbora stopped on its way (``fleet/unsent.py``).
_BY_REASON: Mapping[str, CallEnding] = MappingProxyType(
    {
        "changed_since_it_was_admitted": CallEnding.NOT_SENT,
        "connection_not_opened": CallEnding.NOT_SENT,
        "connection_took_too_long": CallEnding.NOT_SENT,
        "connector_not_in_the_catalog": CallEnding.NOT_SENT,
        "call_could_not_be_made": CallEnding.NOT_SENT,
        # The first try of the read left arbora and brought no answer.
        "read_not_repeated": CallEnding.UNKNOWN,
    }
)


def _held(answer: Any, *path: str) -> Mapping[str, Any]:
    """The object at ``path`` of an answer; empty when there is none."""
    for key in path:
        answer = answer.get(key) if isinstance(answer, Mapping) else None
    return answer if isinstance(answer, Mapping) else {}


def _asks_here(error: Mapping[str, Any]) -> bool:
    """Whether arbora itself asks; a connector can write any id into its error."""
    return error.get("code") in _ASKS and error.get("source") in (None, "arbora")


def _question(answer: Any) -> str | None:
    """The approval item that the call waits for, so that a chat can show the question."""
    error = _held(answer, "error")
    place = (
        _held(error, "details") if _asks_here(error) else _held(answer, "meta", "plan")
    )
    found = place.get("approval_id")
    return found if isinstance(found, str) and found else None


def _said(error: Mapping[str, Any]) -> CallEnding | None:
    """The ending that the details or the code of the refusal name."""
    details = _held(error, "details")
    if details.get("effect_applied") is True:
        return CallEnding.WITHHELD
    by_reason = _BY_REASON.get(str(details.get("reason")))
    return by_reason or _BY_CODE.get(str(error.get("code")))


def _refused(error: Mapping[str, Any]) -> CallEnding:
    known = _said(error)
    if known is not None:
        return known
    # A connector or the engine answers only to what it got.
    past = error.get("source") in ("fleet", "engine")
    return CallEnding.FAILED if past else CallEnding.REFUSED


def ending_of(answer: Any) -> tuple[CallEnding, str | None]:
    """How the call ended, and the id of the question that it waits for."""
    error, question = _held(answer, "error"), _question(answer)
    if question:
        return CallEnding.ASKED, question
    if error:
        return _refused(error), None
    if _held(answer, "meta", "plan"):
        return CallEnding.PLANNED, None
    done = _held(answer).get("ok") is True
    return (CallEnding.OK if done else CallEnding.UNKNOWN), None
