"""The fixed public texts of refusals; no text here holds a value of a call (ARBORA-OPS-R009)."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType

INDETERMINATE_MESSAGE = (
    "Outcome unknown: the request may or may not have taken effect; "
    "verify the target before retrying, using the audit reference"
)
EFFECT_APPLIED_MESSAGE = (
    "The request took effect, but its outcome could not be recorded: do not repeat it; "
    "verify the target, using the audit reference"
)

#: Why a plan is stale whose connector now serves the tool with another definition.
TOOL_CHANGED = "the called tool has another definition than when the plan was made"
#: The same, when the tool says what it said before.
CONNECTOR_CHANGED = (
    "the connector changed: it serves another release than when the plan was made; "
    "ask for the call again, and a person decides about the present release"
)
#: The same, while arbora does not know which release is served, as after a restart.
CONNECTOR_UNREAD = (
    "the connector is being read, and its release is not known yet; "
    "nothing was sent, try again in a moment"
)
#: What a stale plan tells the caller: a code to act on, and the sentence for a person.
STALE_REASONS: Mapping[str, str] = MappingProxyType(
    {
        TOOL_CHANGED: "tool_changed",
        CONNECTOR_CHANGED: "connector_changed",
        CONNECTOR_UNREAD: "connector_is_being_read",
    }
)


RUNS_OF_THE_DAY_MESSAGE = (
    "You started as many runs as one day allows. retry_after_s says how many seconds to "
    "wait"
)

CODE_MESSAGES: Mapping[str, str] = MappingProxyType(
    {
        "SECRET_REFERENCE_REFUSED": (
            "You can name only a secret of your own tenant: "
            "openbao:<mount>/tenants/<tenant>/<path>#<field>. "
            "The operator can name others in the configuration"
        ),
        "PEER_UNREACHABLE": (
            "The peer received nothing: it is safe to send the request again, with a "
            "new idempotency key"
        ),
        "BYPASS_NOT_ALLOWED": (
            "The host does not allow you to let arbora approve in your place. Whoever runs the host allows "
            "it with: arbora-identity bypass allow"
        ),
        "ACCOUNT_CHANGE_UNRECORDED": (
            "Arbora could not finish its record of this change. Either the account was set to disabled or "
            "removed, and another change under way can undo it. Or the engine refused, and the person can still "
            "be put out later. Look at the account, and send the same request again with a new idempotency key"
        ),
        "PEER_UNKNOWN": "No peer hub of this name is registered for your tenant",
        "PEER_CREDENTIAL_UNAVAILABLE": (
            "The credential of this peer hub can not be read: the operator checks its reference"
        ),
        "STEWARD_ROLE_MISSING": (
            "This needs an owner or a steward of the asset. When nobody governs it, "
            "assign an owner first"
        ),
        "FEDERATION_SCOPE_WIDER": "The peer hub may read more topics than you may",
        "TOPIC_NOT_IN_SCOPE": "You or the peer hub may not read this topic",
        "TRANSPORT_UNAVAILABLE": "This arbora has no connection to peer hubs",
        "MESSAGE_NOT_TEXT": "A message of this topic is not text, so it can not be forwarded",
        "RUN_NOT_COMPLETED": (
            "The run ended before it had a result, for the reason in end_reason; what its "
            "steps changed stays changed. With a run_id and attempt, runs.steps reads the finished steps"
        ),
        "UNKNOWN_TOOL": "No connected server offers this tool to you",
        # The engine's own two answers about a graph (ARBORA-OPS-R009.13).
        "PARTIAL_MATERIALIZATION": "The graph is still opening, try again",
        "GRAPH_UNREADABLE": (
            "The stored data of this graph can not be read: trying again does not help; "
            "tell the operator, the engine's log names the graph"
        ),
    }
)
REPLY_NOT_STORED_MESSAGE = (
    "The peer answered, but its reply could not be written to the topic: do not forward "
    "the message again; ask the peer for the reply, using the message id"
)
