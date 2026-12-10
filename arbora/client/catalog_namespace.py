"""The projection core: one pure merge over a served catalog page's items.

ARBORA-CATALOG-PROJECTION-R001.1: the console reads the catalog through the
served catalog operations and merges the items a page returns (tools, prompts,
resources, skills and the other kinds the catalog serves) into one namespace
with a stable path per item, ``<member>/<kind>/<name>``. The member segment is
always present, so a name collision across members resolves by the member and
one raw name never maps to two namespace entries. The order is total:
``(member, kind, name)``.

The core is a pure merge. It imports no engine client, holds no transport
knowledge and keeps no catalog state: every listing reads the current catalog
at query time through the served operations (R002).
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

__all__ = ["ProjectionEntry", "project_namespace"]


@dataclass(frozen=True)
class ProjectionEntry:
    """One namespace row of the projection (R001.1).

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
