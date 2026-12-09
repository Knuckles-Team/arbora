"""The bounded projection cache and its TTL discipline (ARBORA-CATALOG-PROJECTION-R007.2).

L2: the cache helper in :mod:`arbora.api.domain.catalog_projection` is the only
state the projection core offers. Its bounds are enforced at load (construction);
a stale entry re-reads from the served catalog, a miss reads through and never
fabricates an item, and entries are keyed per tenant so one tenant's key never
hits another's entry.

Universe: a synthetic member ``m`` whose served read answers a small entry list.
The read callable is the served-catalog read boundary. The empty-universe rule
holds: a miss over an empty read answers empty, and a test that let the cache
fabricate an item for a miss fails.
"""

from __future__ import annotations

import pytest

from arbora.api.domain.catalog_projection import (
    CACHE_ENTRIES_MAX,
    CACHE_ENTRIES_MIN,
    CACHE_TTL_MAX,
    CACHE_TTL_MIN,
    ProjectionCache,
    ProjectionCacheOverflow,
    ProjectionEntry,
)

# spec: ARBORA-CATALOG-PROJECTION-R007.2


def _entry(name: str) -> ProjectionEntry:
    return ProjectionEntry(
        path=f"m/tool/{name}",
        member="m",
        kind="tool",
        name=name,
        schema_fingerprint=None,
    )


class _Clock:
    """A controllable monotonic clock."""

    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


@pytest.mark.spec("ARBORA-CATALOG-PROJECTION-R007.2")
def test_ttl_expiry_rereads_and_bounds_refuse() -> None:
    clock = _Clock()
    cache = ProjectionCache(entries_per_member=4, ttl_s=10.0, clock=clock)
    reads = {"count": 0}

    def read() -> list[ProjectionEntry]:
        reads["count"] += 1
        return [_entry("a"), _entry("b")]

    # A miss reads through; a fresh hit does not re-read.
    first = cache.get_or_read(tenant="t1", member="m", key="k", read=read)
    assert reads["count"] == 1
    hit = cache.get_or_read(tenant="t1", member="m", key="k", read=read)
    assert reads["count"] == 1
    assert hit == first

    # A stale entry re-reads from the served catalog once the TTL passes.
    clock.now = 11.0
    cache.get_or_read(tenant="t1", member="m", key="k", read=read)
    assert reads["count"] == 2

    # A second tenant's key never hits the first tenant's entry.
    cache.get_or_read(tenant="t2", member="m", key="k", read=read)
    assert reads["count"] == 3

    # The entry bound refuses overflow rather than evicting silently.
    for i in range(4):
        cache.get_or_read(tenant="t3", member="m", key=f"over-{i}", read=read)
    with pytest.raises(ProjectionCacheOverflow):
        cache.get_or_read(tenant="t3", member="m", key="over-4", read=read)


@pytest.mark.spec("ARBORA-CATALOG-PROJECTION-R007.2")
def test_a_miss_never_fabricates_an_item() -> None:
    """Known-bad: a miss answers the served read's answer, never a fabricated item."""
    cache = ProjectionCache(entries_per_member=4, ttl_s=10.0, clock=_Clock())

    def empty_read() -> list[ProjectionEntry]:
        return []

    answered = cache.get_or_read(tenant="t1", member="m", key="k", read=empty_read)
    assert answered == []  # an empty served read is answered empty, not fabricated

    def raising_read() -> list[ProjectionEntry]:
        raise RuntimeError("the served read failed")

    with pytest.raises(RuntimeError):
        cache.get_or_read(tenant="t1", member="m", key="k2", read=raising_read)


@pytest.mark.spec("ARBORA-CATALOG-PROJECTION-R007.2")
def test_bounds_are_enforced_at_load() -> None:
    # The declared bounds refuse construction outside their range.
    with pytest.raises(ValueError):
        ProjectionCache(entries_per_member=CACHE_ENTRIES_MIN - 1)
    with pytest.raises(ValueError):
        ProjectionCache(entries_per_member=CACHE_ENTRIES_MAX + 1)
    with pytest.raises(ValueError):
        ProjectionCache(ttl_s=CACHE_TTL_MIN - 1)
    with pytest.raises(ValueError):
        ProjectionCache(ttl_s=CACHE_TTL_MAX + 1)
    # The declared bounds themselves construct.
    ProjectionCache(entries_per_member=CACHE_ENTRIES_MIN, ttl_s=CACHE_TTL_MAX)
    ProjectionCache(entries_per_member=CACHE_ENTRIES_MAX, ttl_s=CACHE_TTL_MIN)
