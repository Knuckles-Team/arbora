"""Why a step in the folder of a person did not happen, as the run reads it."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType

import acp
from meristem.host_ports import ClientCapabilityRefused

from .session_policy import AcpRefusal, AcpRefusalReason

__all__ = ["client_refusal", "no_yes", "refused"]

#: What a client says about a refused step, in the words that the harness knows.
_CLIENT_REASONS: Mapping[str, str] = MappingProxyType(
    {
        "approval_denied": "person_refused",
        "path_outside_root": "outside_folder",
    }
)
#: The error code of ACP for something that is not there.
_NOT_FOUND = -32002
#: A right that the person does not have now; the model reads one word for all of them.
_NOT_ALLOWED = frozenset(
    {
        AcpRefusalReason.CLIENT_FOLDERS_OFF,
        AcpRefusalReason.NOT_IN_GROUP,
        AcpRefusalReason.LOOPBACK_ONLY,
    }
)


def no_yes(outcome: str | None) -> ClientCapabilityRefused:
    """The person said no, or the question was closed without an answer."""
    said = "person_refused" if outcome == "denied" else "permission_required"
    return ClientCapabilityRefused(said)


def refused(refusal: AcpRefusal) -> ClientCapabilityRefused:
    """The refusal as the run reads it, with the setting that caused it."""
    missing = refusal.reason in _NOT_ALLOWED
    reason = "not_allowed" if missing else refusal.reason.value
    return ClientCapabilityRefused(reason, limit=refusal.setting)


def client_refusal(error: acp.RequestError) -> ClientCapabilityRefused | None:
    if error.code == _NOT_FOUND:
        return ClientCapabilityRefused("not_found")
    said = error.data.get("reason") if isinstance(error.data, dict) else None
    if not isinstance(said, str):
        return None
    reason = said.lower()
    return ClientCapabilityRefused(_CLIENT_REASONS.get(reason, reason))
