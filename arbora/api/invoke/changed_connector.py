"""Before a plan is refused for another release, the connector is asked (ARBORA-OPS-R918.54).

Another process of arbora can have seen the present release already, and a person approved
for it there. What this process knows can be minutes older.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from arbora.api.error_texts import CONNECTOR_CHANGED, CONNECTOR_UNREAD
from arbora.api.invoke.inner_calls import InnerPlan
from arbora.security.operation_result import OpError

__all__ = ["ask_which_release", "bind_release_question"]

logger = logging.getLogger(__name__)


async def _nobody_to_ask(_server: str) -> bool:
    return False


_ask: Callable[[str], Awaitable[bool]] = _nobody_to_ask


def bind_release_question(ask: Callable[[str], Awaitable[bool]]) -> None:
    """Set how a connector is asked; ``ask`` says whether an older release was known."""
    global _ask
    _ask = ask


def _connector_of(arguments: Mapping[str, Any], inner: InnerPlan | None) -> str:
    return inner.server if inner is not None else str(arguments.get("server") or "")


async def ask_which_release(
    refused: OpError | None, arguments: Mapping[str, Any], inner: InnerPlan | None
) -> OpError | None:
    """``refused``, or that the same call is worth another try with the same plan."""
    reason = (refused.details or {}).get("reason") if refused is not None else None
    if reason != CONNECTOR_CHANGED:
        return refused
    if not await _learned(_connector_of(arguments, inner)):
        return refused
    return OpError("PLAN_STALE", {"reason": CONNECTOR_UNREAD})


async def _learned(server: str) -> bool:
    """A connector that can not be asked teaches nothing: the first refusal stays."""
    try:
        return await _ask(server)
    except Exception:
        logger.warning("%s was not asked for its release", server, exc_info=True)
        return False
