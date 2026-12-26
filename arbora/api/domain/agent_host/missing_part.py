"""How a port of arbora tells the harness that a part is missing (ARBORA-A2A-R051.1).

The harness goes on without a part only when a declared way covers the fault. So each port
says which of the two it is: the source could not be read, or arbora refused.
"""

from __future__ import annotations

import logging

from meristem.host_ports import PartRefused, PartUnavailable

from arbora.api.error_kinds import ERROR_KINDS
from arbora.api.errors import ArboraErrorCode

__all__ = ["PartUnclear", "kind_of_code", "missing_part"]

logger = logging.getLogger(__name__)


class PartUnclear(RuntimeError):
    """A write of a port has no known end, so nothing may take its place."""

    code = "OUTCOME_UNKNOWN"

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


def kind_of_code(code: str) -> str:
    """The kind of a code of arbora; one that is not known counts as a refusal."""
    if code not in ArboraErrorCode.__members__:
        return "right"
    return ERROR_KINDS[ArboraErrorCode(code)]


def missing_part(
    op_id: str, code: object, *, writes: bool = False
) -> PartUnavailable | PartRefused | PartUnclear:
    """The fault for an operation that a run did not get an answer from."""
    reason = str(code or "UNAVAILABLE")
    kind = kind_of_code(reason)
    logger.warning("%s gave a run no answer: %s", op_id, reason)
    if kind == "unknown_end" and writes:
        return PartUnclear(reason)
    if kind in {"fault", "unknown_end"}:
        return PartUnavailable(reason)
    return PartRefused(reason)
