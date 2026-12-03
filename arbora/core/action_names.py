"""Action-name classification shared by the fleet catalog and the MCP bridge."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

_DESTRUCTIVE_ACTION_TOKENS = frozenset(
    {"deactivate", "delete", "destroy", "drop", "purge", "remove"}
)

#: Leading action-name tokens that read without mutating.
READ_ACTION_PREFIXES = frozenset(
    {
        "check",
        "count",
        "describe",
        "discover",
        "doctor",
        "explain",
        "export",
        "fetch",
        "find",
        "get",
        "has",
        "history",
        "inspect",
        "list",
        "lookup",
        "metrics",
        "preflight",
        "profile",
        "query",
        "read",
        "recall",
        "report",
        "search",
        "show",
        "status",
        "validate",
        "view",
    }
)


def is_destructive_action(
    action: str,
    operation: Mapping[str, Any] | None = None,
) -> bool:
    """Classify an action using explicit metadata, then exact name tokens."""
    if operation:
        if operation.get("destructive") is not None:
            return bool(operation["destructive"])
        if str(operation.get("http", "")).upper() == "DELETE":
            return True
    return bool(_DESTRUCTIVE_ACTION_TOKENS.intersection(action.casefold().split("_")))


def is_read_name(name: str) -> bool:
    """Whether an action or tool-name token sequence reads without mutating."""
    tokens = [token for token in name.casefold().split("_") if token]
    return bool(tokens) and tokens[0] in READ_ACTION_PREFIXES
