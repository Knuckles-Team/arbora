"""The metadata of a run that only arbora writes; a caller who names one is refused."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from typing import Any

from .run_limit_fields import folded

__all__ = ["OWN_RUN_FIELDS", "named_own_field"]

#: Who asked, over which way in, with which rights and in which run (ARBORA-A2A-R042.2).
OWN_RUN_FIELDS: frozenset[str] = frozenset(
    {
        "allocation_receipt_digest",
        "arbora",
        "arbora_attachments",
        "asked_over",
        "client_principal",
        "client_session_id",
        "model_route",
        "origin",
        "profile_ref",
        "provisioned_instances",
        "source_grant",
        "tool_routes",
    }
)
_FOLDED = frozenset(folded(name) for name in OWN_RUN_FIELDS)
#: Every key that arbora stores on the task of a run begins with this.
_STORED = folded("a2a_")
#: Everyday words, so only the top of the metadata gives them a meaning.
_TOP_ONLY = frozenset({"arbora", "origin"})


def _own(name: str, *, top: bool) -> bool:
    if name in _TOP_ONLY and not top:
        return False
    return name in _FOLDED or (name.startswith(_STORED) and name != _STORED)


def _names(value: Any, *, top: bool = False) -> Iterator[tuple[str, bool]]:
    """Each key at any depth, and whether it stands at the top."""
    if isinstance(value, Mapping):
        for name, inner in value.items():
            yield str(name), top
            yield from _names(inner)
    elif isinstance(value, (list, tuple)):
        for inner in value:
            yield from _names(inner)


def named_own_field(metadata: Mapping[str, Any]) -> str | None:
    """The field of arbora that ``metadata`` names, in any spelling and at any depth."""
    for name, top in _names(metadata, top=True):
        if _own(folded(name), top=top):
            return name
    return None
