"""What arbora knows about a connector call that brought no result (ARBORA-FLEET-R103.6).

Three answers are kept apart. *Not executed*: the connector refused before the call began
and says so. *Refused*: the connector answered with an error. *Unknown*: the call was sent
and the connection ended without an answer, so a change may have happened.
"""

from __future__ import annotations

import contextlib
from collections.abc import Iterable, Iterator, Mapping
from typing import Any

from arbora.api.registry import Effect
from arbora.fleet import child_resilience
from arbora.fleet.server_class import ServerClass, policy_for

__all__ = ["NOT_EXECUTED", "UNKNOWN", "AnswerLost", "answer_expected", "not_executed"]

#: The connector refused before the call began; it can be asked for again.
NOT_EXECUTED = "CHILD_NOT_EXECUTED"
#: The call may have changed something. The journal keeps it open.
UNKNOWN = "INDETERMINATE"
_BEFORE = "before_effect"
#: The client's own error for a connection that ended; a refused session has another code.
_CONNECTION_CLOSED = -32000


class AnswerLost(RuntimeError):
    """The connection ended after the call was sent and before its answer came."""


def _ended(exc: BaseException) -> bool:
    if child_resilience.is_session_dead(exc):
        error = getattr(exc, "error", None)
        return getattr(error, "code", None) == _CONNECTION_CLOSED
    if isinstance(exc, TimeoutError):  # it has an answer of its own, TIMEOUT
        return False
    return isinstance(exc, child_resilience.TRANSPORT_EXCEPTIONS)


def _only_reads(descriptor: Any) -> bool:
    from arbora.fleet.gateway_ops import annotation_effect

    try:
        declared = annotation_effect(getattr(descriptor, "annotations", None))[0]
    except (TypeError, ValueError):
        return False
    return declared is Effect.READ


@contextlib.contextmanager
def answer_expected(descriptor: Any) -> Iterator[None]:
    """Around the one send of a call: a lost answer is unknown, unless the tool reads.

    Raises:
        AnswerLost: the connection ended under a call that may change something.
    """
    try:
        yield
    except Exception as exc:
        leaves = child_resilience._exc_leaves(exc)
        if any(map(_ended, leaves)) and not _only_reads(descriptor):
            raise AnswerLost(
                "the connector did not answer; the call may have run"
            ) from exc
        raise


def not_executed(server: str, leaves: Iterable[BaseException]) -> str:
    """Why the connector did not begin the call, in its own word; else empty.

    Only an own connector is believed: an outside server could hide an effect with it.
    """
    if policy_for(server).server_class is not ServerClass.CONNECTOR:
        return ""
    for leaf in leaves:
        data = getattr(getattr(leaf, "error", None), "data", None)
        if isinstance(data, Mapping) and data.get("stage") == _BEFORE:
            return str(data.get("reason") or "refused")
    return ""
