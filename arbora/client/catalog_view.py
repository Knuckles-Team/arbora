"""The mounted view's filesystem meanings (ARBORA-CATALOG-PROJECTION-R008).

One pure, transport-injected class holds every filesystem meaning the mounted
read-only catalog view serves (R008.1): ``lookup``, ``stat``, ``readdir``,
``read``, ``getxattr`` and ``listxattr``. It takes one ``invoke(op_id, params)``
callable that answers the served value and an injected clock (R008.5); it holds
no transport knowledge, opens no socket and computes no catalog state of its
own. Every byte it serves is read through the served operations only:
``fleet.catalog.list`` (census and member listings), ``fleet.catalog.search``
(tool detail), ``fleet.resources.read`` (resource and skill content),
``fleet.prompts.get`` (prompt content). A tool runs only through ``fleet.call``
elsewhere in the console; the view never invokes a tool.

Layout (R008.1): the root lists the members of the served census; a member
lists its kinds; a kind lists its items. Each item path is the
``<member>/<kind>/<name>`` of :mod:`arbora.client.catalog_namespace`, with every
segment escaped so ``%`` and ``/`` stay inside one segment and a name with a
slash stays one file. Every node is read-only: directories and tool files are
``0555`` (a tool file is an executable launcher, R008.3), content files
``0444``.

Content is digest-verified (R008.2): the first read of a file binds its
``sha256`` and size for the listing window; every later read in that window
must match, or the view refuses ``EIO`` and never serves bytes that disagree
with the digest it showed. Metadata is exposed as extended attributes (R008.4).
A member's items load lazily on first use, behind a lock of that member alone
(R008.5): one slow or unreachable member blocks only its own directory, and a
listing is reused for at most :data:`WINDOW_S` seconds of the injected clock.
"""

from __future__ import annotations

import asyncio
import errno
import hashlib
import json
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any

from arbora.client._models import effect_of
from arbora.client.catalog_namespace import project_namespace
from arbora.client.http import OperationError
from arbora.client.tool_entry import tool_launcher

__all__ = [
    "MAX_MEMBER_ITEMS",
    "MAX_MEMBERS",
    "WINDOW_S",
    "CatalogNode",
    "CatalogView",
    "NodeAttrs",
    "ViewRefused",
]

#: The listing window (R008.5): a census or member listing is reused for at
#: most this many seconds of the injected clock. The kernel entry and attribute
#: timeouts equal it, and a content file whose size is not yet known is never
#: cached by the kernel.
WINDOW_S = 5.0

#: The node caps (R008.1): more members, or more items of one member, refuse
#: ``EOVERFLOW`` — the view never answers a truncated listing.
MAX_MEMBERS = 1_000
MAX_MEMBER_ITEMS = 2_000

#: The served page bound the view reads within (R007.1): ``FleetCatalogParams``
#: validates 1..100, and the view keeps no copy of the bound.
_PAGE_LIMIT = 100

#: The served codes that mean the caller's credential failed (R008.1): an auth
#: or scope refusal maps to ``EACCES``.
_AUTH_CODES = frozenset({"UNAUTHENTICATED", "SCOPE_REQUIRED"})
#: The served code that means the named thing is absent: ``ENOENT``.
_NOT_FOUND_CODE = "NOT_FOUND"

#: The operation whose declared effect a kind's file action enters (R008.4).
#: Immutable at runtime: a module keeps no mutable state (ARBORA-HOST-R039.13).
_ACTION_OP = MappingProxyType(
    {
        "tool": "fleet.call",
        "prompt": "fleet.prompts.get",
        "resource": "fleet.resources.read",
        "skill": "fleet.resources.read",
    }
)

#: The modes (R008.1): directories and tool files ``0555`` (a tool file is an
#: executable launcher), content files ``0444``.
_MODE_DIR = 0o555
_MODE_CONTENT = 0o444
_MODE_TOOL = 0o555

#: The extended attribute names (R008.4).
_X_MEMBER = "user.arbora.member"
_X_KIND = "user.arbora.kind"
_X_EFFECT = "user.arbora.effect"
_X_DIGEST = "user.arbora.digest"
_X_FINGERPRINT = "user.arbora.schema_fingerprint"

#: The skill resource URI a projected skill file is read by (R008.2): the same
#: grammar the console describe read answers.
_SKILL_SCHEME = "skill://"
_SKILL_MAIN = "/SKILL.md"

#: The served invoke: answers the served value of one operation id (R008.1).
Invoke = Callable[[str, Mapping[str, Any]], Awaitable[Any]]
#: The injected clock: monotonic seconds (R008.5).
Clock = Callable[[], float]


class ViewRefused(Exception):
    """A filesystem refusal: the errno the kernel must see (R008.1).

    ``code`` is the errno value; ``reason`` names the served code or the local
    rule that refused. The adapter maps it one-to-one onto the binding.
    """

    def __init__(self, code: int, reason: str) -> None:
        self.code = code
        self.reason = reason
        super().__init__(reason)


@dataclass(frozen=True)
class CatalogNode:
    """One node of the mounted view: the root, a member, a kind or an item.

    ``path`` is the escaped ``<member>/<kind>/<name>`` path (``""`` at the
    root); ``member``, ``kind`` and ``name`` are the raw segments the node
    stands for. ``item`` is the served catalog item of an item node.
    """

    path: str
    depth: int
    member: str | None = None
    kind: str | None = None
    name: str | None = None
    is_dir: bool = True
    item: Mapping[str, Any] | None = None

    @property
    def mode(self) -> int:
        """The read-only mode of the node (R008.1)."""
        if self.is_dir:
            return _MODE_DIR
        return _MODE_TOOL if self.kind == "tool" else _MODE_CONTENT


@dataclass(frozen=True)
class NodeAttrs:
    """The attribute record of one node (R008.5).

    ``attr_timeout`` is ``0.0`` for a content file whose size is not yet
    known, so the kernel never caches it; the entry timeout is always the
    listing window.
    """

    mode: int
    size: int
    attr_timeout: float
    entry_timeout: float


@dataclass(frozen=True)
class _ItemRow:
    """One item row of a member listing: its escaped path and served item."""

    path: str
    member: str
    kind: str
    name: str
    fingerprint: str | None
    item: Mapping[str, Any]


@dataclass
class _MemberListing:
    """One member's listing, its bound digests and its own lock (R008.5).

    ``rows`` is ``None`` until the first read of this member; ``bound`` maps
    an item path to the ``(digest, size)`` its first read bound for the window
    (R008.2); the refresh clears both. The lock is this member's alone: no
    lock is shared across members, so one hanging member blocks only itself.
    """

    rows: list[_ItemRow] | None = None
    bound: dict[str, tuple[str, int]] = field(default_factory=dict)
    read_at: float = float("-inf")
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


def _escape(segment: str) -> str:
    """One path segment escaped: ``%`` and ``/`` stay inside the segment."""
    return segment.replace("%", "%25").replace("/", "%2F")


def _unescape(segment: str) -> str:
    """One escaped segment back to its raw name; a bare ``%`` is literal."""
    out: list[str] = []
    index = 0
    while index < len(segment):
        char = segment[index]
        if char == "%" and index + 2 < len(segment):
            pair = segment[index + 1 : index + 3]
            try:
                out.append(chr(int(pair, 16)))
                index += 3
                continue
            except ValueError:
                pass
        out.append(char)
        index += 1
    return "".join(out)


def _split_path(path: str) -> list[str]:
    """The escaped segments of one view path; the root is ``""``."""
    return [] if not path else path.split("/")


def _refusal(error: OperationError) -> ViewRefused:
    """The errno a served refusal maps to (R008.1).

    ``NOT_FOUND`` is ``ENOENT``; an auth or scope refusal is ``EACCES``; every
    other refusal is ``EIO``. The view never answers a refusal silently.
    """
    if error.code == _NOT_FOUND_CODE:
        return ViewRefused(errno.ENOENT, error.code)
    if error.code in _AUTH_CODES:
        return ViewRefused(errno.EACCES, error.code)
    return ViewRefused(errno.EIO, error.code)


def _digest_of(content: bytes) -> str:
    """The ``sha256:<hex>`` digest the view computes over served bytes."""
    return "sha256:" + hashlib.sha256(content).hexdigest()


def _census_params(cursor: str | None) -> dict[str, Any]:
    """The served census params of one page request (R008.1)."""
    params: dict[str, Any] = {"summary": True, "limit": _PAGE_LIMIT}
    if cursor is not None:
        params["cursor"] = cursor
    return params


def _member_params(member: str, cursor: str | None) -> dict[str, Any]:
    """The served member-scoped listing params of one page request (R008.5)."""
    params: dict[str, Any] = {"servers": [member], "limit": _PAGE_LIMIT}
    if cursor is not None:
        params["cursor"] = cursor
    return params


def _census_rows(value: Any) -> list[Any]:
    """The served census rows, or the ``EIO`` the kernel must see (R008.1)."""
    rows = value.get("servers") if isinstance(value, Mapping) else None
    if not isinstance(rows, list):
        raise ViewRefused(errno.EIO, "census answered no rows")
    return rows


def _census_row_names(rows: list[Any]) -> list[str]:
    """The member name of every served census row (R008.1)."""
    names: list[str] = []
    for row in rows:
        name = row.get("server") if isinstance(row, Mapping) else None
        if not isinstance(name, str) or not name:
            raise ViewRefused(errno.EIO, "census row carries no member")
        names.append(name)
    return names


def _member_page(value: Any) -> list[Any]:
    """The served member page's items, or the ``EIO`` the kernel must see."""
    if not isinstance(value, Mapping) or not isinstance(value.get("items"), list):
        raise ViewRefused(errno.EIO, "member listing answered no page")
    items: list[Any] = value["items"]
    return items


def _member_rows(items: list[Any]) -> list[_ItemRow]:
    """The escaped item rows of one served member page (R008.1).

    The projection core proves the layout's own guarantee: two items that
    would share one path refuse.
    """
    try:
        project_namespace(items)
    except ValueError:
        raise ViewRefused(errno.EIO, "projection path collision") from None
    rows: list[_ItemRow] = []
    for item in items:
        if not isinstance(item, Mapping):
            raise ViewRefused(errno.EIO, "member listing item is not a row")
        entry = project_namespace([item])[0]
        rows.append(
            _ItemRow(
                path=f"{_escape(entry.member)}/{_escape(entry.kind)}/"
                f"{_escape(entry.name)}",
                member=entry.member,
                kind=entry.kind,
                name=entry.name,
                fingerprint=entry.schema_fingerprint,
                item=item,
            )
        )
    return rows


def _next_cursor(rows: Any, cursor: Any, seen: set[str], label: str) -> str | None:
    """The validated continuation cursor of one page, or ``None`` at the end.

    A continuation page with no rows or a repeated cursor refuses ``EIO``
    (R008.1, R008.5); the listing is never silently truncated.
    """
    if not cursor:
        return None
    if not rows:
        raise ViewRefused(errno.EIO, f"{label} page with no rows")
    if str(cursor) in seen:
        raise ViewRefused(errno.EIO, f"{label} cursor repeated")
    seen.add(str(cursor))
    return str(cursor)


def _directory_xattrs(node: CatalogNode) -> dict[str, str]:
    """The extended attributes of a member or kind directory (R008.4)."""
    assert node.member is not None
    values = {_X_MEMBER: node.member}
    if node.depth == 2:
        assert node.kind is not None
        values[_X_KIND] = node.kind
    return values


def _effect_xattr(node: CatalogNode) -> str | None:
    """The effect attribute (R008.4).

    The item's served effect when it names one; otherwise the effect the
    registry declares for the operation the file's action enters.
    """
    assert node.item is not None
    assert node.kind is not None
    served_effect = node.item.get("effect")
    if isinstance(served_effect, str) and served_effect:
        return served_effect
    if node.kind in _ACTION_OP:
        return effect_of(_ACTION_OP[node.kind])
    return None


class CatalogView:
    """The filesystem meanings of the mounted read-only view (R008.1).

    Every method resolves paths against the served census and member listings,
    reads content only through the served reads and refuses with the errno the
    kernel must see. The view holds no store: the census and the per-member
    listings are reused only inside the window (R008.5), and bound digests live
    on the member listing they were bound in (R008.2).
    """

    def __init__(self, invoke: Invoke, clock: Clock) -> None:
        self._invoke = invoke
        self._clock = clock
        self._members: dict[str, _MemberListing] = {}
        self._census: list[str] | None = None
        self._census_at = float("-inf")
        self._census_lock = asyncio.Lock()

    # -- served reads -------------------------------------------------------

    async def _served(self, op_id: str, params: Mapping[str, Any]) -> Any:
        """One served read, its refusals mapped to the errno the kernel sees."""
        try:
            return await self._invoke(op_id, params)
        except OperationError as error:
            raise _refusal(error) from None
        except ViewRefused:
            raise
        except Exception as error:
            raise ViewRefused(errno.EIO, type(error).__name__) from error

    async def _census_members(self) -> list[str]:
        """The member names of the served census, paged (R008.1, R008.5).

        The root reads the census only — no member listing is read to list the
        root. A repeated cursor or a continuation page with no rows refuses
        ``EIO``; more than :data:`MAX_MEMBERS` members refuses ``EOVERFLOW``.
        """
        async with self._census_lock:
            if self._census is not None and self._clock() - self._census_at <= WINDOW_S:
                return self._census
            members: list[str] = []
            seen: set[str] = set()
            cursor: str | None = None
            while True:
                value = await self._served("fleet.catalog.list", _census_params(cursor))
                rows = _census_rows(value)
                members.extend(_census_row_names(rows))
                if len(members) > MAX_MEMBERS:
                    raise ViewRefused(errno.EOVERFLOW, "more members than the cap")
                cursor = _next_cursor(rows, value.get("next_cursor"), seen, "census")
                if cursor is None:
                    break
            self._census = members
            self._census_at = self._clock()
            return members

    async def _member(self, member: str) -> _MemberListing:
        """One member's listing, loaded lazily behind that member's lock.

        A census or member listing is reused for at most :data:`WINDOW_S` of
        the injected clock; after the window the next access reads it again,
        and the refresh binds digests afresh (R008.2, R008.5). An unreachable
        member refuses from its own directory and never lists empty.
        """
        listing = self._members.get(member)
        if listing is None:
            listing = _MemberListing()
            self._members[member] = listing
        async with listing.lock:
            if listing.rows is not None and self._clock() - listing.read_at <= (
                WINDOW_S
            ):
                return listing
            await self._refresh_member(member, listing)
            return listing

    async def _refresh_member(self, member: str, listing: _MemberListing) -> None:
        """Read one member's items through the served member-scoped listing."""
        rows: list[_ItemRow] = []
        seen: set[str] = set()
        cursor: str | None = None
        while True:
            value = await self._served(
                "fleet.catalog.list", _member_params(member, cursor)
            )
            items = _member_page(value)
            # The projection core proves the layout's own guarantee: two
            # items that would share one path refuse (R008.1).
            rows.extend(_member_rows(items))
            if len(rows) > MAX_MEMBER_ITEMS:
                raise ViewRefused(errno.EOVERFLOW, "more items than the cap")
            cursor = _next_cursor(items, value.get("next_cursor"), seen, "member")
            if cursor is None:
                break
        rows.sort(key=lambda row: (row.member, row.kind, row.name))
        listing.rows = rows
        # A fresh listing binds digests afresh: the previous window's bindings
        # never answer past it (R008.2).
        listing.bound = {}
        listing.read_at = self._clock()

    # -- resolution ----------------------------------------------------------

    def _root(self) -> CatalogNode:
        return CatalogNode(path="", depth=0)

    async def _children(self, node: CatalogNode) -> list[tuple[str, CatalogNode]]:
        """The escaped name and node of every child of ``node``, ordered."""
        if node.depth == 0:
            return [
                (
                    _escape(member),
                    CatalogNode(
                        path=_escape(member),
                        depth=1,
                        member=member,
                    ),
                )
                for member in await self._census_members()
            ]
        if node.depth == 1 and node.member is not None:
            return await self._kind_children(node)
        if node.depth == 2 and node.member is not None and node.kind is not None:
            return await self._item_children(node)
        return []

    async def _kind_children(self, node: CatalogNode) -> list[tuple[str, CatalogNode]]:
        """The kind directories of one member directory (R008.1)."""
        assert node.member is not None
        listing = await self._member(node.member)
        kinds = sorted({row.kind for row in listing.rows or ()})
        return [
            (
                _escape(kind),
                CatalogNode(
                    path=f"{_escape(node.member)}/{_escape(kind)}",
                    depth=2,
                    member=node.member,
                    kind=kind,
                ),
            )
            for kind in kinds
        ]

    async def _item_children(self, node: CatalogNode) -> list[tuple[str, CatalogNode]]:
        """The item files of one kind directory, in served order (R008.1)."""
        assert node.member is not None and node.kind is not None
        listing = await self._member(node.member)
        return [
            (
                _escape(row.name),
                CatalogNode(
                    path=row.path,
                    depth=3,
                    member=row.member,
                    kind=row.kind,
                    name=row.name,
                    is_dir=False,
                    item=row.item,
                ),
            )
            for row in listing.rows or ()
            if row.kind == node.kind
        ]

    async def _resolve(self, segments: list[str]) -> CatalogNode:
        """The node one escaped path resolves to, or ``ENOENT``."""
        if not segments:
            return self._root()
        if len(segments) > 3:
            raise ViewRefused(errno.ENOENT, "no path under an item")
        if len(segments) == 1:
            return await self._resolve_member(segments[0])
        if len(segments) == 2:
            return await self._resolve_kind(segments[0], segments[1])
        return await self._resolve_item(segments)

    async def _resolve_member(self, escaped_member: str) -> CatalogNode:
        """The member directory one segment names, checked against the census."""
        member = _unescape(escaped_member)
        if member not in await self._census_members():
            raise ViewRefused(errno.ENOENT, "unknown member")
        return CatalogNode(
            path=_escape(member),
            depth=1,
            member=member,
        )

    async def _resolve_kind(
        self, escaped_member: str, escaped_kind: str
    ) -> CatalogNode:
        """The kind directory one member's second segment names."""
        member = _unescape(escaped_member)
        kind = _unescape(escaped_kind)
        listing = await self._member(member)
        if not any(row.kind == kind for row in listing.rows or ()):
            raise ViewRefused(errno.ENOENT, "unknown kind")
        return CatalogNode(
            path=f"{_escape(member)}/{_escape(kind)}",
            depth=2,
            member=member,
            kind=kind,
        )

    async def _resolve_item(self, segments: list[str]) -> CatalogNode:
        """The item file the third segment names inside its kind."""
        member = _unescape(segments[0])
        kind = _unescape(segments[1])
        name = _unescape(segments[2])
        listing = await self._member(member)
        row = next(
            (
                candidate
                for candidate in listing.rows or ()
                if candidate.kind == kind and candidate.name == name
            ),
            None,
        )
        if row is None:
            raise ViewRefused(errno.ENOENT, "unknown item")
        return CatalogNode(
            path=row.path,
            depth=3,
            member=row.member,
            kind=row.kind,
            name=row.name,
            is_dir=False,
            item=row.item,
        )

    # -- the filesystem operations (R008.1) -----------------------------------

    async def stat(self, path: str) -> CatalogNode:
        """The node of one path; an unknown path is ``ENOENT``."""
        return await self._resolve(_split_path(path))

    async def lookup(self, parent_path: str, escaped_name: str) -> CatalogNode:
        """The child of ``parent_path`` named ``escaped_name``.

        The parent must be a directory: a lookup under a file is ``ENOTDIR``.
        An unknown name is ``ENOENT``.
        """
        parent = await self._resolve(_split_path(parent_path))
        if not parent.is_dir:
            raise ViewRefused(errno.ENOTDIR, "lookup under a file")
        for name, child in await self._children(parent):
            if name == escaped_name:
                return child
        raise ViewRefused(errno.ENOENT, "unknown name")

    async def readdir(self, path: str) -> list[tuple[str, CatalogNode]]:
        """The children of one directory; a file is ``ENOTDIR``."""
        node = await self._resolve(_split_path(path))
        if not node.is_dir:
            raise ViewRefused(errno.ENOTDIR, "readdir on a file")
        return await self._children(node)

    async def attributes(self, path: str) -> NodeAttrs:
        """The attribute record of one node (R008.5).

        A content file whose size is not yet known answers ``attr_timeout``
        ``0.0`` — the kernel never caches it — and a size of ``0``.
        """
        node = await self._resolve(_split_path(path))
        if node.is_dir:
            return NodeAttrs(
                mode=node.mode,
                size=0,
                attr_timeout=WINDOW_S,
                entry_timeout=WINDOW_S,
            )
        assert node.member is not None and node.kind is not None
        if node.kind == "tool":
            launcher = tool_launcher(
                self._namespace_path(node), self._fingerprint(node)
            )
            return NodeAttrs(
                mode=node.mode,
                size=len(launcher.encode("utf-8")),
                attr_timeout=WINDOW_S,
                entry_timeout=WINDOW_S,
            )
        listing = await self._member(node.member)
        bound = listing.bound.get(node.path)
        size = bound[1] if bound is not None else 0
        return NodeAttrs(
            mode=node.mode,
            size=size,
            attr_timeout=WINDOW_S if bound is not None else 0.0,
            entry_timeout=WINDOW_S,
        )

    async def read(self, path: str) -> bytes:
        """The verified bytes of one file (R008.2, R008.3).

        A directory is ``EISDIR``. A tool file answers its launcher bytes.
        A resource or skill reads through ``fleet.resources.read`` with its
        URI, a prompt through ``fleet.prompts.get``; the first read binds the
        ``sha256`` and size for the listing window and every later read in
        that window must match, or the view refuses ``EIO``.
        """
        node = await self._resolve(_split_path(path))
        if node.is_dir:
            raise ViewRefused(errno.EISDIR, "read on a directory")
        assert (
            node.member is not None and node.kind is not None and node.name is not None
        )
        content = await self._content(node)
        return await self._verified(node.member, node.path, content)

    async def _content(self, node: CatalogNode) -> bytes:
        """The served bytes of one item node, before digest verification."""
        assert (
            node.member is not None and node.kind is not None and node.name is not None
        )
        if node.kind == "tool":
            return tool_launcher(
                self._namespace_path(node), self._fingerprint(node)
            ).encode("utf-8")
        if node.kind == "prompt":
            return await self._prompt_content(node)
        if node.kind in ("resource", "skill"):
            return await self._resource_content(node)
        raise ViewRefused(errno.EIO, f"no served content read for {node.kind}")

    async def _prompt_content(self, node: CatalogNode) -> bytes:
        """The rendered prompt bytes from ``fleet.prompts.get`` (R008.1)."""
        assert node.member is not None and node.name is not None
        value = await self._served(
            "fleet.prompts.get", {"server": node.member, "name": node.name}
        )
        if not isinstance(value, Mapping):
            raise ViewRefused(errno.EIO, "prompt read answered no rendering")
        return json.dumps(value, indent=2).encode("utf-8")

    async def _resource_content(self, node: CatalogNode) -> bytes:
        """The text bytes from ``fleet.resources.read`` (R008.1)."""
        assert (
            node.member is not None and node.kind is not None and node.name is not None
        )
        uri = (
            node.name
            if node.kind == "resource"
            else f"{_SKILL_SCHEME}{node.name}{_SKILL_MAIN}"
        )
        value = await self._served(
            "fleet.resources.read", {"server": node.member, "uri": uri}
        )
        text = value.get("text") if isinstance(value, Mapping) else None
        if not isinstance(text, str):
            raise ViewRefused(errno.EIO, "served value carries no text")
        return text.encode("utf-8")

    async def _verified(self, member: str, path: str, content: bytes) -> bytes:
        """Bind the digest of one read, or refuse bytes that disagree."""
        listing = await self._member(member)
        digest = _digest_of(content)
        bound = listing.bound.get(path)
        if bound is None:
            listing.bound[path] = (digest, len(content))
            return content
        if bound[0] != digest:
            raise ViewRefused(errno.EIO, "content digest mismatch")
        return content

    async def getxattr(self, path: str, name: str) -> bytes:
        """The value of one extended attribute; an absent one is ``ENODATA``.

        A file carries the member, kind, effect, digest and (when the item
        carries one) the schema fingerprint (R008.4); a member directory the
        member; a kind directory the member and kind. The view never answers
        an empty value for an absent fingerprint.
        """
        node = await self._resolve(_split_path(path))
        values = await self._xattrs(node)
        if name not in values:
            raise ViewRefused(errno.ENODATA, "no such extended attribute")
        return values[name].encode("utf-8")

    async def listxattr(self, path: str) -> list[str]:
        """The extended attributes one node carries, in order (R008.4)."""
        node = await self._resolve(_split_path(path))
        return list(await self._xattrs(node))

    async def _xattrs(self, node: CatalogNode) -> dict[str, str]:
        """The extended attribute values of one node (R008.4)."""
        if node.depth == 0:
            return {}
        if node.depth <= 2:
            return _directory_xattrs(node)
        return await self._item_xattrs(node)

    async def _item_xattrs(self, node: CatalogNode) -> dict[str, str]:
        """The extended attributes of one item file (R008.4)."""
        assert (
            node.member is not None
            and node.kind is not None
            and node.name is not None
            and node.item is not None
        )
        values: dict[str, str] = {_X_MEMBER: node.member, _X_KIND: node.kind}
        # The effect: the item's served effect when it names one, otherwise
        # the effect the registry declares for the action the file enters.
        effect = _effect_xattr(node)
        if effect is not None:
            values[_X_EFFECT] = effect
        # The digest: a tool's covers its launcher bytes; a content file's is
        # bound by its first read in the window and absent before it.
        if node.kind == "tool":
            launcher = tool_launcher(
                self._namespace_path(node), self._fingerprint(node)
            )
            values[_X_DIGEST] = _digest_of(launcher.encode("utf-8"))
        else:
            listing = await self._member(node.member)
            bound = listing.bound.get(node.path)
            if bound is not None:
                values[_X_DIGEST] = bound[0]
        fingerprint = node.item.get("schema_fingerprint")
        if isinstance(fingerprint, str) and fingerprint:
            values[_X_FINGERPRINT] = fingerprint
        return values

    @staticmethod
    def _namespace_path(node: CatalogNode) -> str:
        """The raw ``<member>/<kind>/<name>`` path of one item node."""
        assert (
            node.member is not None and node.kind is not None and node.name is not None
        )
        return f"{node.member}/{node.kind}/{node.name}"

    @staticmethod
    def _fingerprint(node: CatalogNode) -> str | None:
        """The served schema fingerprint of one item node, when it carries one."""
        if node.item is None:
            return None
        fingerprint = node.item.get("schema_fingerprint")
        return str(fingerprint) if fingerprint else None
