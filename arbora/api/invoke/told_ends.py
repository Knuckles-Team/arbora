"""What the caller of an operation reads about how its call ended.

These functions decide nothing and send nothing. They turn an end into the answer: a lost
end stays lost, and a recorded one names its audit entry.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import replace
from types import MappingProxyType
from typing import Any

from arbora.api.errors import FleetRefusal
from arbora.api.invoke.action_class import DIRECT_CALL_REQUIRED
from arbora.api.invoke.hooks import HookOutcome
from arbora.api.invoke.raised_refusals import OperationRefused, typed_refusal
from arbora.core.call_ending import CallEnding, ending_of
from arbora.core.fleet_errors import ToolNotCallable
from arbora.security.operation_result import OpError, OpResult

__all__ = [
    "APPLIED_DETAIL",
    "LOST",
    "conflict_code",
    "hooked",
    "refused_by_authority",
    "refused_effect",
    "require_source_block",
    "unresolved_effect",
    "unsettled",
    "with_audit_ref",
    "with_handle",
]

_logger = logging.getLogger(__name__)

#: Nobody knows whether a call with one of these ends ran.
LOST = frozenset({"INDETERMINATE", "TIMEOUT"})
#: What a failed record adds to its error: the marker only when the effect took place.
APPLIED_DETAIL: Mapping[bool, Mapping[str, bool]] = MappingProxyType(
    {True: {"effect_applied": True}, False: {}}
)


def conflict_code(refused: str) -> str:
    """The code of a conflict in the journal; without a plan the key was used before."""
    return (
        refused if refused in {"PLAN_MISMATCH", "UNAVAILABLE"} else "INVALID_ARGUMENT"
    )


def _for_the_caller(exc: OperationRefused) -> bool:
    """Whether the caller can do something with the refusal as it is."""
    asked_wrong = exc.code == "INVALID_ARGUMENT"
    return asked_wrong or exc.details.get("reason") == DIRECT_CALL_REQUIRED


def refused_effect(exc: OperationRefused, not_ready: Mapping[str, Any]) -> OpError:
    if exc.code == "UNAVAILABLE":
        return OpError("UNAVAILABLE", {**not_ready, **exc.details})
    if _for_the_caller(exc):
        return OpError(exc.code, exc.details)
    _logger.warning("fleet effect authority refused fleet.call: %s", exc.code)
    return OpError("UNAVAILABLE", {"reason": "fleet effect authority unavailable"})


def refused_by_authority(exc: OperationRefused | FleetRefusal) -> OpError:
    """The answer to a refusal; a fleet one: the caller's own account there is missing."""
    from arbora.api.mcp.discovery import not_ready_detail

    if isinstance(exc, FleetRefusal):
        return typed_refusal(exc)
    return refused_effect(exc, not_ready_detail())


def unresolved_effect(exc: Exception) -> OpError:
    """The refusal of a fleet call whose effect could not be decided."""
    if isinstance(exc, ToolNotCallable):
        return OpError("UNKNOWN_TOOL", {"nearest": list(exc.nearest)})
    return OpError("UNAVAILABLE", {"reason": "fleet effect authority unavailable"})


def with_audit_ref(result: OpResult | OpError, audit_ref: str) -> OpResult | OpError:
    """A recorded success carries the audit reference of its own call.

    ``_record`` is the one place the audit entry is written, so it is the one
    place its reference is attached: every in-process caller (plan steps
    included) reads ``details['audit_ref']``. The effect journal stored the
    bare result first, so a replay is stamped with the replaying call's own
    reference.
    """
    if not audit_ref or not isinstance(result, OpResult):
        return result
    return replace(result, details={**result.details, "audit_ref": audit_ref})


def unsettled(governed: bool, audit_ref: str, ungoverned_code: str) -> OpError:
    """The end of a call whose outcome nobody knows; only a governed one says so."""
    return OpError(
        "INDETERMINATE" if governed else ungoverned_code,
        {"audit_ref": audit_ref} if audit_ref else {},
    )


def with_handle(refusal: OpError, audit_ref: str) -> OpError:
    """A lost answer names the audit entry with which a person checks the target."""
    if not audit_ref or refusal.code not in LOST:
        return refusal
    return replace(refusal, details={**refusal.details, "audit_ref": audit_ref})


def _may_have_run(refusal: OpResult | OpError) -> bool:
    """Whether a refusal says that the call ran, or that nobody knows."""
    if not isinstance(refusal, OpError):
        return False
    told = {
        "code": refusal.code,
        "details": dict(refusal.details),
        "source": refusal.source,
    }
    ending, _question = ending_of({"error": told})
    return ending in (CallEnding.UNKNOWN, CallEnding.WITHHELD)


def hooked(result: OpResult | OpError, outcome: HookOutcome) -> OpResult | OpError:
    """What the caller reads after the hooks have seen the result."""
    if _may_have_run(result):
        # The hook has seen it, but nobody may read "nothing was done" in its place.
        return result
    if outcome.error is not None:
        applied = APPLIED_DETAIL[not isinstance(result, OpError)]
        return OpError(outcome.error.code, {**outcome.error.details, **applied})
    if isinstance(result, OpError):
        return result
    return replace(result, value=outcome.subject)


def require_source_block(op: Any, result: OpResult | OpError) -> OpResult | OpError:
    """A ``source_authority`` operation's result carries the engine's sources block."""
    from arbora.api.ops._common import require_sources_block
    from arbora.api.registry.spec import SOURCE_AUTHORITY

    if SOURCE_AUTHORITY not in op.tags or isinstance(result, OpError):
        return result
    try:
        require_sources_block(result.value)
    except OperationRefused as exc:
        return typed_refusal(exc)
    return result
