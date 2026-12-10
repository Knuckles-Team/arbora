"""The console listing over the served catalog and its bounds (ARBORA-CATALOG-PROJECTION R001.2/R002/R007/R007.1).

L2: these tests run the real ``arbora tools list`` against the served app over
the synthetic fleet catalog of :mod:`tests.api._catalog_projection_support`.
The projection has no operation of its own: the console reads the served
``fleet.catalog.list`` and projects its page. Each test states the catalog
universe it drives (members, kinds, item counts), and the empty-universe rule
holds: a test that asserts a listing refuses a vacuous pass, and an empty
reachable catalog answers a valid empty listing only for a discovery-scoped
caller (R002).
"""

from __future__ import annotations

import asyncio

import pytest

from tests.api._catalog_projection_support import (
    console_list,
    projection_harness,
    resource_item,
    served_app,
    tool_item,
)
from tests.client._stub_transport import StubTransport, identity_reader

# spec: ARBORA-CATALOG-PROJECTION-R001.2
# spec: ARBORA-CATALOG-PROJECTION-R002
# spec: ARBORA-CATALOG-PROJECTION-R007
# spec: ARBORA-CATALOG-PROJECTION-R007.1


def _paths(out: str) -> list[str]:
    return [line.split("\t")[0] for line in out.splitlines() if line]


@pytest.mark.spec("ARBORA-CATALOG-PROJECTION-R001.2")
def test_the_listing_reads_the_served_catalog_with_no_operation_of_its_own() -> None:
    """The registry carries no projection op or route; ``list`` reads ``fleet.catalog.list``."""
    from arbora.api.ops.registry_factory import get_registry
    from arbora.client import tools_cli

    registry = get_registry()
    # Known-bad: a separate projection operation or route is a second listing.
    assert registry.get("catalog.projection.list") is None
    assert all(
        op.http is None or op.http.path != "/api/v1/catalog/projection"
        for op in registry
    )
    stub = StubTransport(
        {"fleet.catalog.list": {"items": [], "next_cursor": None, "servers": []}}
    )
    assert tools_cli.main(["list"], transport=stub, read=identity_reader()) == 0
    assert [call[0] for call in stub.calls] == ["fleet.catalog.list"]


@pytest.mark.spec("ARBORA-CATALOG-PROJECTION-R002")
def test_listing_is_live_and_bounds_refuse() -> None:
    """The listing reads the current catalog; an unreachable catalog refuses."""
    # Universe: one member ``m``, four tools.
    items = [tool_item("m", n) for n in ("a", "b", "c", "d")]
    state = asyncio.run(projection_harness(items))
    app = served_app(state)

    code, first, _ = console_list(app)
    assert code == 0
    assert _paths(first) == ["m/tool/a", "m/tool/b", "m/tool/c", "m/tool/d"]

    # A catalog change is visible at the next listing: no refresh step.
    state.items.append(tool_item("m", "e"))
    code, second, _ = console_list(app)
    assert code == 0
    assert _paths(second) == [*_paths(first), "m/tool/e"]

    # An unreachable catalog refuses UNAVAILABLE (exit 4) and never answers empty.
    unreachable = asyncio.run(projection_harness(items, reachable=False))
    code, out, err = console_list(served_app(unreachable))
    assert code == 4
    assert out == ""
    assert "UNAVAILABLE" in err

    # An empty reachable catalog lists nothing and succeeds (discovery-scoped caller).
    empty = asyncio.run(projection_harness([]))
    code, out, err = console_list(served_app(empty))
    assert (code, out, err) == (0, "", "")


@pytest.mark.spec("ARBORA-CATALOG-PROJECTION-R007")
def test_bounds_refuse_at_the_served_route() -> None:
    """An over-bound limit is a usage error; a fuller catalog names its continuation."""
    # Universe: one member serving the page limit plus one tool (5 + 1).
    items = [tool_item("m", f"tool-{i}") for i in range(6)]
    state = asyncio.run(projection_harness(items))
    app = served_app(state)

    # Over the served bound (FleetCatalogParams.limit le=100): usage error, no call.
    code, out, _ = console_list(app, "--limit", "101")
    assert (code, out) == (2, "")
    assert state.dispatches == []

    code, out, err = console_list(app, "--limit", "5")
    assert code == 0
    assert len(_paths(out)) == 5
    assert err.startswith("next_cursor: ")


@pytest.mark.spec("ARBORA-CATALOG-PROJECTION-R007.1")
def test_listing_beyond_cap_refuses_not_truncates() -> None:
    """Known-bad: a page with more items behind it never ends silently."""
    # Universe: one member, three tools and one resource.
    items = [tool_item("m", n) for n in ("a", "b", "c")] + [resource_item("m", "doc")]
    state = asyncio.run(projection_harness(items))
    app = served_app(state)

    code, page_one, err = console_list(app, "--limit", "2")
    assert code == 0
    cursor = err.removeprefix("next_cursor: ").strip()
    assert cursor, "a page with more items behind it must name its continuation"

    # The continuation reads the rest; together the pages are the whole universe.
    code, page_two, err = console_list(app, "--limit", "2", "--cursor", cursor)
    assert code == 0
    assert err == ""
    assert sorted(_paths(page_one) + _paths(page_two)) == [
        "m/resource/doc",
        "m/tool/a",
        "m/tool/b",
        "m/tool/c",
    ]

    # A zero limit and a cursor beyond the served bound are usage errors.
    assert console_list(app, "--limit", "0")[0] == 2
    assert console_list(app, "--cursor", "x" * 1025)[0] == 2
