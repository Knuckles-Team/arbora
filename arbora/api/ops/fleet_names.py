"""What each connector calls itself, for a person who looks at the fleet."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any


def with_declared_names(declarations: Any, status: Any) -> Any:
    """Add the ``title`` and ``category`` each connector states of itself (ARBORA-FLEET-R122).

    Both come from the declaration of an admitted connector and are null for any other
    one: no connector is named here, and an unadmitted server states nothing.
    """
    children = status.get("children") if isinstance(status, Mapping) else None
    if not isinstance(children, Mapping):
        return status
    named = {
        name: (
            {**child, **_declared_names(declarations, name)}
            if isinstance(child, Mapping)
            else child
        )
        for name, child in children.items()
    }
    return {**status, "children": named}


def _declared_names(declarations: Any, server: str) -> dict[str, str | None]:
    admitted = declarations is not None and declarations.deployed_pack(server)
    held = declarations.declaration_of(server) if admitted else None
    declared = held if isinstance(held, Mapping) else {}
    card = declared.get("dashboard")
    category = card.get("category") if isinstance(card, Mapping) else None
    return {"title": _label(declared.get("title")), "category": _label(category)}


def _label(value: Any) -> str | None:
    """A label of at most 128 visible characters, or nothing: another party wrote it."""
    return value if isinstance(value, str) and _fits(value) else None


def _fits(text: str) -> bool:
    return 0 < len(text) <= 128 and text.isprintable()
