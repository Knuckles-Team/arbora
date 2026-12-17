"""The load-policy primitives the fleet's load and pin operations share."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from arbora.fleet.catalog_items import CatalogItem
from arbora.fleet.session_loads import LoadCapExceeded


def loaded_ids(loaded: Any) -> list[str]:
    """The bounded item-id list a load-cap refusal payload carries."""
    return [
        row["id"]
        for row in loaded
        if isinstance(row, Mapping) and isinstance(row.get("id"), str)
    ]


def load_cap_refusal(exc: LoadCapExceeded) -> Any:
    """The stable refusal a session/pinned cap overflow becomes."""
    from arbora.api.invoke.pipeline import OperationRefused

    return OperationRefused(
        "LOAD_CAP_EXCEEDED",
        {"cap": exc.cap, "loaded_items": loaded_ids(exc.loaded)},
    )


def item_binding(item: CatalogItem) -> tuple[str, ...]:
    """Bind a loaded grant to catalog identity and the exact upstream target."""
    return (item.id, item.kind, item.server or "", item.name)


def require_delegate_scope(caller: Any) -> None:
    if "mcp:delegate" not in caller.effective_scopes:
        raise PermissionError("mcp:delegate is required")
