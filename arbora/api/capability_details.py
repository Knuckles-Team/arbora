"""What a refusal about a capability tells the caller (ARBORA-FLEET-R121)."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

__all__ = ["capability_details", "matching_text", "short_names"]

_CAPABILITY_ID = re.compile(r"[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*){0,5}")
_CAPABILITY_REASON = re.compile(r"[A-Z][A-Z_]{0,63}")


def short_names(values: Any) -> list[str] | None:
    if not isinstance(values, (list, tuple)) or not values or len(values) > 64:
        return None
    if any(not isinstance(item, str) or len(item) > 128 for item in values):
        return None
    return list(values)


def matching_text(value: object, shape: re.Pattern[str]) -> str | None:
    return value if isinstance(value, str) and shape.fullmatch(value) else None


def _refused_declarations(value: object) -> list[dict[str, str]]:
    """Each refused declaration as its server and Arbora's own reason, bounded."""
    if not isinstance(value, (list, tuple)) or len(value) > 16:
        return []
    return [
        {"server": row["server"][:128], "reason": row["reason"][:120]}
        for row in value
        if isinstance(row, Mapping)
        and isinstance(row.get("server"), str)
        and isinstance(row.get("reason"), str)
    ]


def capability_details(details: Mapping[str, Any]) -> dict[str, Any]:
    """The capability nobody provides, why, and the declaration that fixes it.

    ARBORA-FLEET-R121: the capability id and reason are closed shapes; the
    fix text and the connector names are Arbora-authored or registry names,
    bounded; a refused declaration names its server and Arbora's own reason.
    """
    fix = details.get("fix")
    found: dict[str, Any] = {
        "capability": matching_text(details.get("capability"), _CAPABILITY_ID),
        "reason": matching_text(details.get("reason"), _CAPABILITY_REASON),
        "fix": fix if isinstance(fix, str) and len(fix) <= 240 else None,
        "declared_by_unadmitted": short_names(details.get("declared_by_unadmitted")),
        "excluded": short_names(details.get("excluded")),
        "providers": short_names(details.get("providers")),
        "refused_declarations": _refused_declarations(
            details.get("refused_declarations")
        )
        or None,
    }
    return {key: value for key, value in found.items() if value is not None}
