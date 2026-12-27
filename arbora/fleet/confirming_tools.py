"""Tools whose child cancelled a call that nobody had confirmed (ARBORA-FLEET-R077)."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from arbora.api.errors import FleetRefusal
from arbora.fleet.own_approval import claims_approval

if TYPE_CHECKING:
    from arbora.fleet.gateway_ops import AdmittedTool

__all__ = ["ConfirmingTools"]

#: Most (server, tool) pairs remembered as asking for a confirmation.
_MAX_CONFIRMING_TOOLS = 4_096


def _says_cancelled(value: Any) -> bool:
    return isinstance(value, Mapping) and value.get("cancelled") is True


def _decoded(block: Any) -> Any:
    """What a text block holds as JSON, when it can be the word of a cancelled call."""
    text = block.get("text") if isinstance(block, Mapping) else None
    if not isinstance(text, str) or '"cancelled"' not in text:
        return None
    try:
        return json.loads(text)
    except ValueError:
        return None


def _child_cancelled(result: Any) -> bool:
    """Whether a child answered ``{"cancelled": true}`` (declined confirmation)."""
    if not isinstance(result, Mapping):
        return False
    structured = result.get("structuredContent", result.get("structured_content"))
    blocks = (_decoded(block) for block in result.get("content") or ())
    return any(map(_says_cancelled, (result, structured, *blocks)))


class ConfirmingTools:
    """Tools whose child cancelled an unconfirmed call (ARBORA-FLEET-R077).

    Their next call is classified destructive, so it is planned and confirmed.
    One instance per fleet (ARBORA-HOST-R039.2); bounded at
    ``_MAX_CONFIRMING_TOOLS`` pairs.
    """

    __slots__ = ("_tools",)

    def __init__(self) -> None:
        self._tools: set[tuple[str, str]] = set()

    def __contains__(self, pair: object) -> bool:
        return pair in self._tools

    def needs_confirmation(
        self, server: str, tool: str, descriptor: AdmittedTool, arguments: Any = None
    ) -> bool:
        declared = getattr(descriptor, "confirm_argument", False) is True
        told = (server, tool) in self._tools
        return any((declared, told, claims_approval(arguments)))

    def judged_by_call(self, server: str, tool: str, descriptor: AdmittedTool) -> bool:
        """Whether only the flag of the pack stands between the call and a plain plan.

        An effect the operator set, a call that needs a person each time, service
        authority and a tool that once cancelled an unconfirmed call keep the plan.
        """
        return (
            descriptor.effect_by_call
            and descriptor.effect_override is None
            and descriptor.credential_mode == "delegated"
            and not descriptor.attended_only
            and (server, tool) not in self._tools
        )

    def refuse_cancelled(self, result: Any, server: str, tool: str) -> Any:
        """Never report a cancelled child call as ok (ARBORA-FLEET-R077)."""
        if not _child_cancelled(result):
            return result
        if len(self._tools) < _MAX_CONFIRMING_TOOLS:
            self._tools.add((server, tool))
        raise FleetRefusal(
            "CONFIRMATION_REQUIRED",
            server,
            tool,
            detail=(
                "the child cancelled the call because it was not confirmed; call "
                "act(op='fleet.call') again without execute to get a plan_ref, then "
                "resubmit it with plan_ref and execute=true"
            ),
        )
