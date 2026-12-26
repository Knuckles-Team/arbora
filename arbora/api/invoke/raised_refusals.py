"""The refusal behind what a dispatch raised, however the dispatch path wrapped it."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

from arbora.api.engine_rights import engine_answer
from arbora.api.errors import EngineRefusal, FleetRefusal
from arbora.api.invoke.fault_causes import leaves_of
from arbora.core.a2a_errors import A2ARefusal
from arbora.core.fleet_errors import FleetScopeRequired
from arbora.security.operation_result import OpError

__all__ = ["OperationRefused", "grouped_refusal", "settled_refusal", "typed_refusal"]

_logger = logging.getLogger(__name__)


class OperationRefused(Exception):
    """A composite handler refusal retained by the shared invoke boundary."""

    def __init__(self, code: str, details: Mapping[str, Any] | None = None) -> None:
        self.code = code
        self.details = details or {}
        super().__init__(code)


def settled_refusal(exc: BaseException) -> OpError | None:
    """A refusal that is certain, however the dispatch path raised it."""
    return grouped_refusal(exc) or _single_refusal(exc)


def _single_refusal(exc: BaseException) -> OpError | None:
    """The refusal of the one fault behind a failed dispatch."""
    return _missing_right(exc) or _service_refusal(exc)


def _service_refusal(exc: BaseException) -> OpError | None:
    """What the run service or the engine refused."""
    return _task_refusal(exc) or _engine_response_refusal(exc)


def _task_refusal(exc: BaseException) -> OpError | None:
    """The run service refused; its code is the same at every door (ARBORA-A2A-R042.2)."""
    leaves = leaves_of(exc)
    if len(leaves) != 1 or not isinstance(leaves[0], A2ARefusal):
        return None
    return OpError(leaves[0].code, leaves[0].details())


def _missing_right(exc: BaseException) -> OpError | None:
    """The fleet's last check of the caller's rights refused, before anything was sent."""
    leaves = leaves_of(exc)
    if len(leaves) != 1 or not isinstance(leaves[0], FleetScopeRequired):
        return None
    return OpError("SCOPE_REQUIRED", {"missing_scopes": list(leaves[0].missing)})


def _engine_response_refusal(exc: BaseException) -> OpError | None:
    """An engine refusal raised past the typed engine helpers keeps the engine's code.

    A dispatch path that calls the engine client directly (the WorkItem
    reads of the task authority run through the blocking bridge) raises the
    client's own ``EngineResponseError``. The engine refused, so the outcome
    is certain: it answers with the engine's registered code and its contract
    status, never ``INTERNAL`` (ARBORA-OPS-R009.11). The engine's diagnostic
    detail stays in the server log. An unregistered code stays ``INTERNAL``.
    """
    from medulla import EngineResponseError

    from arbora.api.engine_errors import ENGINE_ERRORS
    from arbora.api.ops.engine_calls import refusal_code

    leaves = leaves_of(exc)
    if len(leaves) != 1 or not isinstance(leaves[0], EngineResponseError):
        return None
    code = refusal_code(leaves[0].code, leaves[0].detail)
    if code not in ENGINE_ERRORS:
        return None
    _logger.warning("engine refused the dispatch with %s: %s", code, leaves[0].detail)
    return typed_refusal(EngineRefusal(code))


def grouped_refusal(exc: BaseException) -> OpError | None:
    """A typed refusal the transport task group wrapped is still that refusal.

    An ``ExceptionGroup`` whose leaves are exactly one typed refusal answers
    with that refusal's code (ARBORA-FLEET-R015.1) instead of an unsettled
    outcome: the refusal is certain, only the wrapper made it look unknown.
    """
    if not isinstance(exc, BaseExceptionGroup):
        return None
    leaves = leaves_of(exc)
    if len(leaves) != 1:
        return None
    if isinstance(leaves[0], (OperationRefused, EngineRefusal, FleetRefusal)):
        return typed_refusal(leaves[0])
    return None


def typed_refusal(exc: OperationRefused | EngineRefusal | FleetRefusal) -> OpError:
    if isinstance(exc, OperationRefused):
        return OpError(exc.code, exc.details)
    if isinstance(exc, EngineRefusal):
        # Error envelope validates against canonical generated evidence. No
        # handwritten code table or import-time generated metadata fallback.
        return engine_answer(exc)
    details = {"server": exc.server, "tool": exc.tool, **exc.told}
    if exc.detail is not None:
        details["detail"] = exc.detail
    return OpError(exc.code, details, source="fleet")
