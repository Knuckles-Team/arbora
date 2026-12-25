"""The answer of a call that arbora stopped before it was sent (ARBORA-FLEET-R101.26).

Between the admission of a call and its sending arbora reads the tool again, opens a
connection and asks once more. Each place that can stop the call there answers with one of
the reasons of :class:`Why`: nothing was sent, and whether the call is worth another try.

Only arbora makes such an answer: the kind of the object says it, never its text or its
fields, so a connector can not claim for its own answer that nothing was sent.
"""

from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum
from types import MappingProxyType
from typing import TYPE_CHECKING, Any

from arbora.fleet.protocol_compat import mcp_types_module

if TYPE_CHECKING:
    from mcp_types import CallToolResult
else:
    CallToolResult = mcp_types_module().CallToolResult

__all__ = ["AdmissionChanged", "Unsent", "Why", "unsent"]


class Why(StrEnum):
    """What stopped the call."""

    CHANGED = "changed_since_it_was_admitted"
    NOT_REPEATED = "read_not_repeated"
    NOT_OPENED = "connection_not_opened"
    TOO_SLOW = "connection_took_too_long"
    NOT_CONFIGURED = "connector_not_in_the_catalog"
    NOT_MADE = "call_could_not_be_made"


_AGAIN = "Send the call again with a new key."
_TOLD: Mapping[Why, Mapping[str, Any]] = MappingProxyType(
    {
        Why.CHANGED: {
            "next_step": f"Nothing was sent. Changed since the call was admitted: "
            f"{{what}}. {_AGAIN}",
            "retry_after_s": 1,
        },
        Why.NOT_REPEATED: {
            "next_step": "The first try of this read brought no answer, and the second "
            f"was not sent. Changed meanwhile: {{what}}. {_AGAIN}",
            "retry_after_s": 1,
        },
        Why.NOT_OPENED: {
            "next_step": "Nothing was sent. The connector could not be reached. "
            f"{_AGAIN}",
            "retry_after_s": 5,
        },
        Why.TOO_SLOW: {
            "next_step": "Nothing was sent. The connector took too long to open the "
            f"connection. {_AGAIN}",
            "retry_after_s": 5,
        },
        Why.NOT_CONFIGURED: {
            "next_step": "Nothing was sent. The connector is switched off or its entry "
            "was refused. An operator reads the reason in fleet.status.",
        },
        Why.NOT_MADE: {
            "next_step": "Nothing was sent. Arbora could not make this call, and the "
            "same call will not work. The detail names the reason.",
        },
    }
)


class AdmissionChanged(Exception):
    """What a call rests on changed before one of its sends."""

    def __init__(self, what: str, why: Why = Why.CHANGED) -> None:
        super().__init__(what)
        self.why = why


class Unsent(CallToolResult):
    """The call was not sent; ``why`` and ``what`` say what stopped it.

    Only a read is ever tried twice. When its second try is stopped, the first one had left
    arbora, and :attr:`Why.NOT_REPEATED` says so.
    """

    why: Why
    what: str

    def told(self) -> dict[str, Any]:
        """The reason, the next step and whether another try helps."""
        told = dict(_TOLD[self.why])
        step = str(told["next_step"]).format(what=self.what)
        return {"reason": self.why.value, **told, "next_step": step}


def unsent(what: str, why: Why = Why.CHANGED) -> Unsent:
    sent = {Why.NOT_REPEATED: "the first try went out"}.get(why, "nothing was sent")
    text = f"{sent}; {why.value.replace('_', ' ')}: {what}"
    fields: dict[str, Any] = {
        "content": [{"type": "text", "text": text}],
        "structuredContent": {"error": {"code": "UNAVAILABLE", "message": text}},
        "isError": True,
        "why": why,
        "what": what,
    }
    return Unsent.model_validate(fields)
