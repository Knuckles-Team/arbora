"""What a refusal says to its caller where the code alone does not say what to do."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType

__all__ = ["BY_CODE", "EFFECT_APPLIED", "INDETERMINATE", "REPLY_NOT_STORED"]

INDETERMINATE = (
    "Outcome unknown: the request may or may not have taken effect; "
    "verify the target before retrying, using the audit reference"
)
EFFECT_APPLIED = (
    "The request took effect, but its outcome could not be recorded: do not repeat it; "
    "verify the target, using the audit reference"
)


BY_CODE: Mapping[str, str] = MappingProxyType(
    {
        "PEER_UNREACHABLE": (
            "The peer received nothing: it is safe to send the request again, with a "
            "new idempotency key"
        ),
        "STEWARD_ROLE_MISSING": (
            "This needs an owner or a steward of the asset. When nobody governs it, "
            "assign an owner first"
        ),
        # The engine's own two answers about a graph (ARBORA-OPS-R009.13).
        "PARTIAL_MATERIALIZATION": "The graph is still opening, try again",
        "GRAPH_UNREADABLE": (
            "The stored data of this graph can not be read: trying again does not help; "
            "tell the operator, the engine's log names the graph"
        ),
    }
)
REPLY_NOT_STORED = (
    "The peer answered, but its reply could not be written to the topic: do not forward "
    "the message again; ask the peer for the reply, using the message id"
)
