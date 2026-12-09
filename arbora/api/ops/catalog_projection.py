"""The served namespace listing ``catalog.projection.list`` (R002).

One served read operation projects the caller-visible fleet catalog into the
namespace of ARBORA-CATALOG-PROJECTION: the handler composes the served fleet
catalog reads through :func:`~arbora.api.ops.nested_invoke.invoke_registered`
(the composition pattern at ``arbora/api/ops/ecosystem.py``) and merges them
with the projection core. The listing reads the current catalog at query time:
no mount, snapshot or refresh concept exists, a catalog change is visible at
the next listing, an empty visible catalog answers a valid empty list for a
discovery-scoped caller, and an unreachable catalog refuses ``UNAVAILABLE``
and never answers empty. Writes: none.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from pydantic import BaseModel, Field

from arbora.api.domain.catalog_projection import (
    CONTEXT_BUDGET_MAX,
    CONTEXT_BUDGET_MIN,
    CONTEXT_BUDGET_TOKENS_PER_ITEM,
    CURSOR_MAX_CHARS,
    PAGE_LIMIT_DEFAULT,
    PAGE_LIMIT_MAX,
    PAGE_LIMIT_MIN,
    project_namespace,
)
from arbora.api.ops.nested_invoke import invoke_registered
from arbora.api.registry import (
    Composite,
    Effect,
    HttpShape,
    OpSpec,
    Surface,
    Verb,
)


class CatalogProjectionParams(BaseModel):
    """The listing params; they mirror the served page bounds (R002/R007.1).

    ``limit`` 1..100 (default 50), ``cursor`` at most 1024 characters and
    ``context_budget_tokens`` 256..1,000,000 — the ``FleetCatalogParams``
    bounds reused unchanged. ``kinds``, ``servers`` and ``member`` filter the
    namespace; ``member`` narrows the listing to one member and refuses a
    contradiction with ``servers``.
    """

    kinds: tuple[str, ...] = ()
    servers: tuple[str, ...] = ()
    member: str | None = Field(default=None, min_length=1, max_length=128)
    cursor: str | None = Field(default=None, max_length=CURSOR_MAX_CHARS)
    limit: int = Field(default=PAGE_LIMIT_DEFAULT, ge=PAGE_LIMIT_MIN, le=PAGE_LIMIT_MAX)
    context_budget_tokens: int | None = Field(
        default=None, ge=CONTEXT_BUDGET_MIN, le=CONTEXT_BUDGET_MAX
    )


class ProjectionEntryRow(BaseModel):
    """One served namespace row (the R002 result shape)."""

    path: str
    member: str
    kind: str
    name: str
    schema_fingerprint: str | None = None


class ProjectionPage(BaseModel):
    """The listing result: ordered entries, the page continuation and the
    explicit ``truncated`` flag (true only when a result shape truncates)."""

    items: list[ProjectionEntryRow] = Field(default_factory=list)
    next_cursor: str | None = None
    truncated: bool = False


class ProjectionListResult(BaseModel):
    """The served envelope value of ``catalog.projection.list``."""

    value: ProjectionPage


async def handle_catalog_projection_list(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Project the caller-visible catalog namespace through served reads.

    The handler composes the served fleet catalog read as the caller and
    merges it with the projection core. Every refusal is typed: a malformed
    namespace (an item without a member, a path collision) refuses
    ``UNAVAILABLE`` rather than answering a namespace that dropped an item.
    """
    from arbora.api.invoke.pipeline import OperationRefused

    servers = tuple(params["servers"])
    member = params["member"]
    if member is not None:
        if servers and member not in servers:
            raise OperationRefused(
                "INVALID_ARGUMENT",
                {"field": "member", "reason": "member is not in servers"},
            )
        servers = (member,)
    arguments: dict[str, Any] = {
        "kinds": tuple(params["kinds"]),
        "servers": servers,
        "cursor": params["cursor"],
        "limit": params["limit"],
        "context_budget_tokens": params["context_budget_tokens"],
    }
    page = await invoke_registered(context, "fleet.catalog.list", arguments)
    value = page.get("value", page) if isinstance(page, Mapping) else page
    if not isinstance(value, Mapping):
        raise OperationRefused(
            "UNAVAILABLE", {"reason": "catalog read answered no page"}
        )
    items = value.get("items")
    if not isinstance(items, list):
        raise OperationRefused(
            "UNAVAILABLE", {"reason": "catalog read answered no items"}
        )
    try:
        entries = project_namespace(items)
    except ValueError as exc:
        raise OperationRefused(
            "UNAVAILABLE", {"reason": "catalog namespace unmergeable"}
        ) from exc
    return {
        "value": {
            "items": [
                {
                    "path": entry.path,
                    "member": entry.member,
                    "kind": entry.kind,
                    "name": entry.name,
                    "schema_fingerprint": entry.schema_fingerprint,
                }
                for entry in entries
            ],
            "next_cursor": value.get("next_cursor"),
            "truncated": _truncated(params, value, items),
        }
    }


def _truncated(
    params: Mapping[str, Any], value: Mapping[str, Any], items: list[Any]
) -> bool:
    """Whether the result shape truncates: the context budget shrank the page.

    The served catalog read bounds a page by its context budget; a projection
    whose effective bound sits below the requested limit answers a truncated
    shape and flags it explicitly (R007.1: truncation is never silent).
    """
    limit = int(params["limit"])
    budget = params.get("context_budget_tokens")
    if budget is None:
        return False
    effective = min(limit, max(1, int(budget) // CONTEXT_BUDGET_TOKENS_PER_ITEM))
    return effective < limit and len(items) >= effective


def operations() -> tuple[OpSpec, ...]:
    return (
        OpSpec(
            id="catalog.projection.list",
            verb=Verb.FIND,
            summary="List the caller-visible catalog namespace, live at query time",
            examples=("list the catalog namespace",),
            params=CatalogProjectionParams,
            result=ProjectionListResult,
            binding=Composite(
                handler="arbora.api.ops.catalog_projection.handle_catalog_projection_list"
            ),
            scopes=frozenset({"mcp:discover"}),
            surfaces=frozenset({Surface.MCP, Surface.HTTP}),
            http=HttpShape(method="GET", path="/api/v1/catalog/projection"),
            effect=Effect.READ,
        ),
    )


specs = operations


__all__ = [
    "CatalogProjectionParams",
    "ProjectionEntryRow",
    "ProjectionListResult",
    "ProjectionPage",
    "handle_catalog_projection_list",
    "operations",
    "specs",
]
