"""The fields that limit a run, and the one check whether a message names one."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Any

__all__ = ["RUN_LIMIT_FIELDS", "RUN_LIMIT_NOT_ENFORCED", "folded", "named_run_limit"]

#: The closed code of a run refused because the host would not hold its limit.
RUN_LIMIT_NOT_ENFORCED = "RUN_LIMIT_NOT_ENFORCED"
#: Each limits what a run may do, or whose instructions it follows.
RUN_LIMIT_FIELDS: frozenset[str] = frozenset(
    {
        "assistant_profile_ref",
        "delegated_grants",
        "role_instance_id",
        "scope_ceiling",
        "tool_allowlist",
    }
)


def folded(name: str) -> str:
    """``name`` without case and separators: ``toolAllowlist`` is ``tool_allowlist``."""
    return "".join(filter(str.isalnum, name)).casefold()


_BY_FOLDED: Mapping[str, str] = MappingProxyType(
    {folded(field): field for field in RUN_LIMIT_FIELDS}
)


def named_run_limit(metadata: Mapping[str, Any]) -> str | None:
    """The limit that ``metadata`` names, whatever its spelling and value, or ``None``.

    An empty value counts: it may mean "nothing is allowed", so a run that ignores it
    would do more than its caller asked for.
    """
    for name in metadata:
        field = _BY_FOLDED.get(folded(str(name)))
        if field is not None:
            return field
    return None
