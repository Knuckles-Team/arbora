"""Why a turn ended without its answer, in words that name no private detail."""

from __future__ import annotations

import acp

from .limits import AcpLimits

__all__ = ["limit_reached", "run_failure"]

#: What the harness says about a spent budget, and the limit that it is about.
_BUDGETS = (
    ("run timed out", "run_seconds"),
    ("request_limit", "run_requests"),
)


def limit_reached(name: str) -> acp.RequestError:
    """A limit ended the turn; the person can change its setting."""
    setting = AcpLimits.setting(name)
    return acp.RequestError(
        -32001, "Limit reached", {"reason": "limit_reached", "setting": setting}
    )


def run_failure(error: str | None) -> acp.RequestError:
    """The end of a failed run; only the kind of an unknown failure is told."""
    kind, _, said = (error or "").partition(":")
    if kind == "budget":
        for words, name in _BUDGETS:
            if words in said:
                return limit_reached(name)
    cause = kind if kind.isidentifier() else "unknown"
    return acp.RequestError(
        -32001, "Run failed", {"reason": "run_failed", "cause": cause}
    )
