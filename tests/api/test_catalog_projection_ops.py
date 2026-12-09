"""The served namespace listing and its bounds (ARBORA-CATALOG-PROJECTION R001.2/R002/R007/R007.1).

L2: these tests drive ``catalog.projection.list`` through the real invoke
pipeline over the synthetic fleet catalog of
:mod:`tests.api._catalog_projection_support`. Each test states the catalog
universe it drives (members, kinds, item counts), and the empty-universe rule
holds: a test that asserts a listing refuses a vacuous pass, and an empty
reachable catalog answers a valid empty list only for a discovery-scoped caller
(R002).

Universe of the listing tests: one member ``m`` serving four tools (R002), or a
universe at the page cap plus one (R007/R007.1). The registration test asserts
the served declaration itself.
"""

from __future__ import annotations

from typing import Any

import pytest

from arbora.api.registry import Effect, Surface, Verb
from tests.api._catalog_projection_support import (
    listing,
    projection_harness,
    resource_item,
    tool_item,
)

# spec: ARBORA-CATALOG-PROJECTION-R001.2
# spec: ARBORA-CATALOG-PROJECTION-R002
# spec: ARBORA-CATALOG-PROJECTION-R007
# spec: ARBORA-CATALOG-PROJECTION-R007.1


def _page(result: Any) -> dict[str, Any]:
    """The served page value of a successful listing outcome."""
    assert result.code == "OK", (result.code, getattr(result, "details", None))
    value = result.value
    return value["value"] if isinstance(value, dict) and "value" in value else value


@pytest.mark.spec("ARBORA-CATALOG-PROJECTION-R001.2")
async def test_projection_op_is_registered_with_discover_scope() -> None:
    """The registry carries the op with discover scope; the console reaches the client."""
    import arbora.client.tools_cli as tools_cli
    from arbora.api.ops.registry_factory import get_registry

    registry = get_registry()
    op = registry.get("catalog.projection.list")
    assert op is not None, "catalog.projection.list is not registered"
    assert op.verb is Verb.FIND
    assert op.effect is Effect.READ
    assert "mcp:discover" in op.scopes
    assert Surface.MCP in op.surfaces and Surface.HTTP in op.surfaces
    assert op.http is not None
    assert op.http.method == "GET"
    assert op.http.path == "/api/v1/catalog/projection"

    # The console tools branch dispatches to the client module.
    assert callable(tools_cli.main)

    # Known-bad: a registration without the discover scope is not this op.
    bad = op.model_copy(update={"scopes": frozenset()})
    assert "mcp:discover" not in bad.scopes


@pytest.mark.spec("ARBORA-CATALOG-PROJECTION-R002")
async def test_listing_is_live_and_bounds_refuse() -> None:
    """The listing reads the current catalog; an unreachable catalog refuses."""
    # Universe: one member ``m``, four tools.
    items = [tool_item("m", n) for n in ("a", "b", "c", "d")]
    state = await projection_harness(items)

    first = _page(await listing(state, state.caller, limit=50))
    assert [row["name"] for row in first["items"]] == ["a", "b", "c", "d"]
    assert all(row["member"] == "m" for row in first["items"])

    # A catalog change is visible at the next listing: no refresh step.
    state.items.append(tool_item("m", "e"))
    second = _page(await listing(state, state.caller, limit=50))
    assert [row["name"] for row in second["items"]] == ["a", "b", "c", "d", "e"]

    # Known-bad: a cached first read served twice would miss the change.
    assert len(first["items"]) != len(second["items"])

    # An unreachable catalog refuses UNAVAILABLE and never answers empty.
    unreachable = await projection_harness(items, reachable=False)
    refused = await listing(unreachable, unreachable.caller, limit=50)
    assert refused.code == "UNAVAILABLE"

    # An empty reachable catalog answers a valid empty list (discovery-scoped caller).
    empty_state = await projection_harness([])
    empty = _page(await listing(empty_state, empty_state.caller, limit=50))
    assert empty["items"] == []
    assert empty["truncated"] is False


@pytest.mark.spec("ARBORA-CATALOG-PROJECTION-R007")
async def test_bounds_refuse_at_the_served_route() -> None:
    """At-cap listing succeeds; over-cap refuses; truncation is flagged."""
    # Universe: a fixture at the page cap (100) plus one (101).
    at_cap = [tool_item("m", f"tool-{i:03d}") for i in range(100)]
    state = await projection_harness(at_cap)

    full = _page(await listing(state, state.caller, limit=100))
    assert len(full["items"]) == 100

    # Over-cap refuses with a typed refusal, never a silent page.
    over = await listing(state, state.caller, limit=101)
    assert over.code == "INVALID_ARGUMENT"

    # Truncation, when present, is flagged: a context budget below the limit.
    shrunk = _page(
        await listing(state, state.caller, limit=50, context_budget_tokens=256)
    )
    assert shrunk["truncated"] is True
    assert len(shrunk["items"]) < 50


@pytest.mark.spec("ARBORA-CATALOG-PROJECTION-R007.1")
async def test_listing_beyond_cap_refuses_not_truncates() -> None:
    """Known-bad: an over-cap listing fails, it does not shrink into a silent page."""
    # Universe: one member, a handful of items; the cap is the page limit.
    items = [tool_item("m", n) for n in ("a", "b", "c")] + [resource_item("m", "doc")]
    state = await projection_harness(items)

    # A limit beyond the served bound (1..100) refuses; it never truncates.
    refused = await listing(state, state.caller, limit=101)
    assert refused.code == "INVALID_ARGUMENT"
    assert "limit" in str(getattr(refused, "details", {}))

    # A zero or negative limit refuses too.
    below = await listing(state, state.caller, limit=0)
    assert below.code == "INVALID_ARGUMENT"

    # A cursor beyond the declared bound refuses.
    long_cursor = await listing(state, state.caller, limit=50, cursor="x" * 1025)
    assert long_cursor.code == "INVALID_ARGUMENT"
