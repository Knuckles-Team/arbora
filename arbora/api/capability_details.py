"""What a refusal about a capability tells the caller (ARBORA-FLEET-R121)."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

__all__ = [
    "capability_details",
    "group_details",
    "load_cap_details",
    "rate_details",
    "matching_text",
    "near_details",
    "short_names",
    "verb_details",
    "too_large_details",
]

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


def group_details(details: Mapping[str, Any]) -> dict[str, Any]:
    """The offending group name a group refusal carries, never a free text."""
    group = details.get("group")
    if not isinstance(group, str) or len(group) > 128:
        return {}
    return {"group": group}


def load_cap_details(details: Mapping[str, Any]) -> dict[str, Any]:
    """Which cap overflowed plus the bounded id lists it names.

    A pinned-cap refusal names ``cap: pinned`` and the pinned list; a
    session-cap refusal names the loaded items (ARBORA-FLEET-R059.6)."""
    projected: dict[str, Any] = {}
    cap = details.get("cap")
    if cap in {"pinned", "session"}:
        projected["cap"] = cap
    for key in ("loaded_items", "pinned"):
        names = short_names(details.get(key))
        if names is not None:
            projected[key] = names
    return projected


def rate_details(details: Mapping[str, Any]) -> dict[str, int]:
    """The limit of a day and the seconds to wait; both are numbers of arbora."""
    named = {name: details.get(name) for name in ("limit_per_day", "retry_after_s")}
    return {
        name: value
        for name, value in named.items()
        if type(value) is int and 0 < value <= 10**9
    }


def comes_again(details: Mapping[str, Any], retryable: bool) -> bool:
    """Whether another try can help: a refusal that names its seconds says so itself."""
    return retryable or "retry_after_s" in details


def too_large_details(details: Mapping[str, Any]) -> dict[str, Any]:
    """Which part of a request is too large, and the most that arbora takes."""
    field, limit = details.get("field"), details.get("limit")
    if type(limit) is not int or limit <= 0:
        return {}
    named = isinstance(field, str) and re.fullmatch(r"[a-z][a-z0-9_.]{0,63}", field)
    return {"limit": limit, **({"field": field} if named else {})}


def near_details(details: Mapping[str, Any]) -> dict[str, Any]:
    """The names that exist, for one that does not (ARBORA-FLEET-R170.4)."""
    near = short_names(details.get("nearest"))
    return {} if near is None else {"nearest": near}


def verb_details(details: Mapping[str, Any]) -> dict[str, Any]:
    """The verb that the operation has, for a call with another one."""
    verb = details.get("verb")
    known = isinstance(verb, str) and re.fullmatch(r"[a-z]{1,16}", verb)
    return {"verb": verb} if known else {}
