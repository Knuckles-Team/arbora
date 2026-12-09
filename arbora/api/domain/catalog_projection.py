"""The projection core: one merge over the caller-visible served catalog reads.

ARBORA-CATALOG-PROJECTION-R001.1: the core merges the catalog item view that
the served fleet reads return (tools, prompts, resources, skills and the other
kinds the catalog serves) into one namespace with a stable path per item,
``<member>/<kind>/<name>``. The member segment is always present, so a name
collision across members resolves by the member and one raw name never maps to
two namespace entries. The order is total: ``(member, kind, name)``.

The core is a pure merge. It imports no engine client, holds no transport
knowledge and keeps no catalog state: the served listing reads the current
catalog at query time (R002), and the bounded cache helper below is the only
state the core offers, for an adapter that re-reads through it (R007.2). The
console and filesystem adapters present this core only through served
operations; neither reaches the engine.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any

__all__ = [
    "ProjectionEntry",
    "ProjectionCache",
    "ProjectionCacheOverflow",
    "project_namespace",
    "CACHE_ENTRIES_MAX",
    "CACHE_ENTRIES_MIN",
    "CACHE_ENTRIES_PER_MEMBER_DEFAULT",
    "CACHE_TTL_MAX",
    "CACHE_TTL_MIN",
    "CACHE_TTL_SECONDS_DEFAULT",
    "CONTEXT_BUDGET_MAX",
    "CONTEXT_BUDGET_MIN",
    "CONTEXT_BUDGET_TOKENS_PER_ITEM",
    "CURSOR_MAX_CHARS",
    "PAGE_LIMIT_DEFAULT",
    "PAGE_LIMIT_MAX",
    "PAGE_LIMIT_MIN",
    "VIEW_NODE_CAP",
]

# ---------------------------------------------------------------------------
# Declared bounds (ARBORA-CATALOG-PROJECTION-R007.1). The page bounds reuse
# the served fleet page bounds unchanged; the node cap is the filesystem
# view's listing bound, aligned with the catalog scale bound of
# ARBORA-FLEET-R026.1. A projection beyond a cap refuses; it never truncates
# silently, and a result shape that truncates carries an explicit flag.
# ---------------------------------------------------------------------------

PAGE_LIMIT_MIN = 1
PAGE_LIMIT_MAX = 100
PAGE_LIMIT_DEFAULT = 50
CURSOR_MAX_CHARS = 1_024
CONTEXT_BUDGET_MIN = 256
CONTEXT_BUDGET_MAX = 1_000_000

#: The filesystem view node cap (R006/R007.1); the served listing pages by
#: ``PAGE_LIMIT_MAX`` instead.
VIEW_NODE_CAP = 65_536

#: The served catalog read shrinks a page to ``context_budget_tokens //`` this
#: many tokens at most (``FleetCatalog.search``); a projection whose effective
#: bound sits below the requested limit answers a truncated shape and flags it
#: (R002/R007.1: truncation is never silent).
CONTEXT_BUDGET_TOKENS_PER_ITEM = 80

# ---------------------------------------------------------------------------
# Cache and TTL discipline (ARBORA-CATALOG-PROJECTION-R007.2). The bounds are
# enforced at load (construction); a stale entry re-reads from the served
# catalog, a miss never fabricates an item, and the cache is keyed per tenant
# so one tenant's key never hits another's entry.
# ---------------------------------------------------------------------------

CACHE_ENTRIES_PER_MEMBER_DEFAULT = 256
CACHE_ENTRIES_MIN = 1
CACHE_ENTRIES_MAX = 1_024
CACHE_TTL_SECONDS_DEFAULT = 300.0
CACHE_TTL_MIN = 1.0
CACHE_TTL_MAX = 3_600.0


@dataclass(frozen=True)
class ProjectionEntry:
    """One namespace row of the projection (R002 result shape).

    ``path`` is ``<member>/<kind>/<name>``; the member segment is always
    present. ``schema_fingerprint`` is the catalog item's schema fingerprint
    when the item carries one, and ``None`` otherwise.
    """

    path: str
    member: str
    kind: str
    name: str
    schema_fingerprint: str | None


#: The catalog id grammar the member falls back to when a served item carries
#: no server: ``fleet:<kind>:<member>/<name>`` and ``connector:<member>/<name>``.
_ID_SEGMENT = re.compile(r"[:/]")


def _member_of(item: Mapping[str, Any]) -> str:
    """The member an item belongs to: its server, else its id's member segment.

    A served item that names neither refuses: the namespace never drops an
    item silently, so the merge fails loud instead of inventing a member.
    """
    server = item.get("server")
    if isinstance(server, str) and server:
        return server
    ident = str(item.get("id") or "")
    # The member is the segment before the item name in the id: after the
    # last scheme colon and up to the first slash.
    tail = ident.rpartition(":")[2] or ident
    member = _ID_SEGMENT.split(tail, 1)[0] if tail else ""
    if not member or "/" in member:
        raise ValueError("catalog item carries no member")
    return member


def project_namespace(items: Iterable[Mapping[str, Any]]) -> list[ProjectionEntry]:
    """Merge caller-visible catalog items into one ordered namespace.

    One entry per item, ordered by ``(member, kind, name)``. The merge proves
    its own guarantee: two distinct items that would share one path refuse, so
    one raw name never maps to two namespace entries. An empty item set is a
    valid empty namespace (R002: an empty visible catalog answers empty).
    """
    entries: list[ProjectionEntry] = []
    seen: set[str] = set()
    for item in items:
        member = _member_of(item)
        kind = str(item.get("kind") or "")
        name = str(item.get("name") or "")
        if not kind or not name:
            raise ValueError("catalog item carries no kind or name")
        path = f"{member}/{kind}/{name}"
        if path in seen:
            raise ValueError("projection path collision")
        seen.add(path)
        fingerprint = item.get("schema_fingerprint")
        entries.append(
            ProjectionEntry(
                path=path,
                member=member,
                kind=kind,
                name=name,
                schema_fingerprint=str(fingerprint)
                if fingerprint is not None
                else None,
            )
        )
    entries.sort(key=lambda entry: (entry.member, entry.kind, entry.name))
    return entries


class ProjectionCacheOverflow(Exception):
    """A projection cache would hold more than its declared per-member bound."""


class ProjectionCache:
    """The bounded, per-tenant, TTL cache helper of the projection (R007.2).

    The helper holds at most ``entries_per_member`` entries per member, with a
    TTL of ``ttl_s`` seconds; both bounds are enforced at load (construction)
    and declared above. A stale entry is re-read from the served catalog; a
    miss reads through and never fabricates an item. Entries are keyed by
    ``(tenant, member, key)``, so a second tenant's key never hits the first
    tenant's entry, and the cache holds no secret and no cross-tenant data.
    """

    def __init__(
        self,
        *,
        entries_per_member: int = CACHE_ENTRIES_PER_MEMBER_DEFAULT,
        ttl_s: float = CACHE_TTL_SECONDS_DEFAULT,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if not CACHE_ENTRIES_MIN <= entries_per_member <= CACHE_ENTRIES_MAX:
            raise ValueError(
                "projection cache entry bound is outside its declared range"
            )
        if not CACHE_TTL_MIN <= ttl_s <= CACHE_TTL_MAX:
            raise ValueError("projection cache TTL is outside its declared range")
        self.entries_per_member = entries_per_member
        self.ttl_s = ttl_s
        self._clock = clock
        self._store: dict[
            tuple[str, str, str], tuple[float, list[ProjectionEntry]]
        ] = {}
        self._counts: dict[tuple[str, str], int] = {}

    def get_or_read(
        self,
        *,
        tenant: str,
        member: str,
        key: str,
        read: Callable[[], list[ProjectionEntry]],
    ) -> list[ProjectionEntry]:
        """The cached entries while fresh, else one fresh read.

        A stale entry re-reads; a miss reads through; an insert beyond the
        member bound refuses :class:`ProjectionCacheOverflow` rather than
        evicting silently or fabricating an item.
        """
        cache_key = (str(tenant), str(member), str(key))
        hit = self._store.get(cache_key)
        if hit is not None:
            stored_at, entries = hit
            if self._clock() - stored_at < self.ttl_s:
                return entries
            del self._store[cache_key]
            self._counts[(cache_key[0], cache_key[1])] = max(
                0, self._counts.get((cache_key[0], cache_key[1]), 1) - 1
            )
        entries = read()
        if not isinstance(entries, list):
            raise ValueError("the served read answered no entry list")
        self._insert(cache_key, list(entries))
        return entries

    def _insert(
        self, cache_key: tuple[str, str, str], entries: list[ProjectionEntry]
    ) -> None:
        slot = (cache_key[0], cache_key[1])
        count = self._counts.get(slot, 0)
        if count >= self.entries_per_member:
            raise ProjectionCacheOverflow(
                f"projection cache holds at most {self.entries_per_member} "
                "entries per member"
            )
        self._store[cache_key] = (self._clock(), entries)
        self._counts[slot] = count + 1
