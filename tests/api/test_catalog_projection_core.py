"""The projection core merge and collision rules (ARBORA-CATALOG-PROJECTION-R001.1).

L1: the core is a pure merge over the caller-visible served reads. These tests
drive :func:`~arbora.api.domain.catalog_projection.project_namespace` directly —
no engine, no transport — and prove the three guarantees the row names: a stable
``<member>/<kind>/<name>`` path, a total ``(member, kind, name)`` order, and a
colliding raw name carrying its member so one name never maps to two entries.

Universe: two members (``alpha``, ``beta``) each serving one raw tool name
``read``, plus one resource. That is three items, two of which share the raw name
``read``. The empty-universe case refuses: a merge over no items is asserted to
be an empty namespace, and a test that silently accepted a dropped entry fails.
"""

from __future__ import annotations

import pytest

from arbora.api.domain.catalog_projection import (
    ProjectionEntry,
    project_namespace,
)

# spec: ARBORA-CATALOG-PROJECTION-R001.1


#: The declared universe: alpha and beta each serve the raw tool name ``read``;
#: alpha also serves one resource. Three items, one raw-name collision.
UNIVERSE: list[dict[str, object]] = [
    {"id": "fleet:tool:alpha/read", "kind": "tool", "name": "read", "server": "alpha"},
    {"id": "fleet:tool:beta/read", "kind": "tool", "name": "read", "server": "beta"},
    {
        "id": "fleet:resource:alpha/doc",
        "kind": "resource",
        "name": "doc",
        "server": "alpha",
    },
]


def _paths(entries: list[ProjectionEntry]) -> list[str]:
    return [entry.path for entry in entries]


@pytest.mark.spec("ARBORA-CATALOG-PROJECTION-R001.1")
def test_namespace_merge_and_collision_rules() -> None:
    entries = project_namespace(UNIVERSE)

    # One entry per item: the collision is resolved by the member, never dropped.
    assert len(entries) == len(UNIVERSE)
    assert _paths(entries) == [
        "alpha/resource/doc",
        "alpha/tool/read",
        "beta/tool/read",
    ]

    # The two colliding raw names stay distinct: each carries its member.
    read_paths = [entry.path for entry in entries if entry.name == "read"]
    assert sorted(read_paths) == ["alpha/tool/read", "beta/tool/read"]
    assert len(set(read_paths)) == 2

    # The order is total: (member, kind, name).
    order = [(entry.member, entry.kind, entry.name) for entry in entries]
    assert order == sorted(order)

    # The member segment is always present in the path.
    for entry in entries:
        assert entry.path.startswith(f"{entry.member}/")
        assert entry.path == f"{entry.member}/{entry.kind}/{entry.name}"


@pytest.mark.spec("ARBORA-CATALOG-PROJECTION-R001.1")
def test_a_dropped_collision_entry_fails_the_merge() -> None:
    """Known-bad: two items that would share one path refuse, never drop."""
    collision = [
        {"id": "fleet:tool:alpha/x", "kind": "tool", "name": "x", "server": "alpha"},
        {"id": "fleet:tool:alpha/x", "kind": "tool", "name": "x", "server": "alpha"},
    ]
    with pytest.raises(ValueError):
        project_namespace(collision)


@pytest.mark.spec("ARBORA-CATALOG-PROJECTION-R001.1")
def test_an_item_without_a_member_refuses() -> None:
    """Known-bad: an item naming neither server nor a member-bearing id refuses."""
    with pytest.raises(ValueError):
        project_namespace([{"id": "", "kind": "tool", "name": "x"}])


@pytest.mark.spec("ARBORA-CATALOG-PROJECTION-R001.1")
def test_an_empty_universe_is_an_empty_namespace() -> None:
    """Empty universe: a valid empty namespace, and a gate never reads it as success."""
    assert project_namespace([]) == []
    # A merge that silently fabricated an entry for the empty universe fails.
    assert len(project_namespace([])) == 0
