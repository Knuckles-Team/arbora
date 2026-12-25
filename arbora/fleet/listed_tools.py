"""Tools that a running release lists and its finished pack lacks (ARBORA-FLEET-R041.32).

An application behind a connector can start late, and its tools appear then. The release
does not state them, so arbora adds them to the pack that it imports and keeps them in a
record of their own, beside the pack. What the pack states stays as it is. An added tool
asks for each call, whatever the server says about it.

The record belongs to one release. The next start puts the same tools beside the same
pack, so the content is the same and nothing is written, also while the application is
closed.
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import logging
import threading
import time
import zlib
from collections.abc import Awaitable, Callable, Collection, Iterable, Mapping, Sequence
from concurrent.futures import Future
from dataclasses import dataclass, field, replace
from typing import Any, Final, cast

from medulla.connector_pack import (
    ConnectorPackArchiveBuilder,
    ConnectorPackEntryContent,
)
from medulla.generated.connector_pack import PackAnnotations, PackEntryKind
from medulla.generated.storage import (
    decode_kv_cas,
    decode_kv_get,
    decode_kv_scan,
    send_kv_cas,
    send_kv_get,
    send_kv_scan,
)
from scion_sdk.artifacts import delivered_pack
from scion_sdk.artifacts.tools import ToolArtifactKind
from scion_sdk.contracts import CapturedArtifact, ServerIdentity

from arbora.fleet.configured_fleet import release_digest
from arbora.fleet.pack_statement import pack_tools, tool_differences
from arbora.fleet.stored_bodies import MAX_UNPACKED
from arbora.fleet.tool_rows import tools_digest
from arbora.semantic_provisioning import bind_session_graph

__all__ = [
    "ORIGIN",
    "Completed",
    "ListedTools",
    "ListedToolsMoved",
    "ListedToolsTooLarge",
    "report_of",
]

logger = logging.getLogger(__name__)

NAMESPACE: Final = "arbora.listed-tools"
_PAGE: Final = 100
_MAX_PAGES: Final = 1000
#: How often a write is tried again over a record that another process has changed.
_TRIES: Final = 5
#: A list that is out of date is asked for again after this time at the soonest.
ASK_AGAIN_S: Final = 1_500.0
#: Where an added tool comes from; its entry in the engine says so.
ORIGIN: Final = "listed_by_running_release"

#: Gives the client and the graph of the tenant.
Connect = Callable[[], tuple[Any, str]]
#: Asks the running release which tools it lists for everybody.
Ask = Callable[[], Awaitable[Sequence[Any]]]


class ListedToolsTooLarge(ValueError):
    """The pack and the added tools together are over the bound of one pack."""

    code = "LISTED_TOOLS_TOO_LARGE"

    def __init__(self, connector: str, size: int, bound: int) -> None:
        super().__init__(
            f"{self.code}: {connector} has {size} bytes with the tools that it lists "
            f"beside its pack, and a pack holds at most {bound}"
        )


class ListedToolsMoved(RuntimeError):
    """The record of a connector changed under each try to write it; a later pass tries."""

    code = "LISTED_TOOLS_MOVED"

    def __init__(self, connector: str) -> None:
        super().__init__(f"{self.code}: {connector}")


class _NotRead(RuntimeError):
    """The read of the records was given up by the one who had begun it."""


@dataclass(frozen=True, slots=True)
class _Record:
    """The added tools of one connector, as one version of its record holds them."""

    release: str = ""
    tools: tuple[Any, ...] = ()
    version: int = 0


_NONE: Final = _Record()


@dataclass(frozen=True, slots=True)
class Completed:
    """A pack with the tools that its running release added."""

    pack: Any
    #: The names of the added tools.
    added: tuple[str, ...] = ()
    #: The added tools that the server does not list now; ``None`` when it did not say.
    absent: tuple[str, ...] | None = None
    #: The tools in which the server and the pack differ (ARBORA-FLEET-R041.29).
    differences: tuple[Mapping[str, Any], ...] = ()
    #: Why listed tools were not added.
    refused: str = ""


@dataclass(slots=True)
class ListedTools:
    """The added tools of each connector, for the release that listed them."""

    _kept: dict[str, _Record] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock)
    #: The list that was last compared with the pack of a connector, and when.
    _compared_with: dict[str, tuple[str, float]] = field(default_factory=dict)
    #: The read of the records that everybody of this pass shares, on any thread.
    _reading: Future[None] | None = None

    def read_again(self) -> None:
        """The next question reads the records anew: another process may have added."""
        with self._lock:
            self._reading = None

    def compared(self, connector: str, listed: str) -> bool:
        """Whether the list with this digest has been compared with the pack already.

        ``""`` stands for a list that is out of date. The server is asked for it again,
        but not more often than the regular pass comes by.
        """
        digest, at = self._compared_with.get(connector, ("", float("-inf")))
        if listed:
            return digest == listed
        return time.monotonic() - at < ASK_AGAIN_S

    async def complete(
        self,
        pack: Any,
        *,
        evidence: str,
        listed: str | None,
        ask: Ask,
        connect: Connect,
    ) -> Completed:
        """``pack`` with every tool that this release has listed so far.

        ``listed`` is the digest of the last list of the server, ``""`` for a list that
        is out of date and ``None`` when nobody may take it for everybody's. The server is
        asked only when the list is neither the one of the pack nor the completed one.
        """
        release, added = release_digest(evidence), ()
        if evidence:
            await self._loaded(connect)
            added = self._of(pack, release)
        whole = _with_tools(pack, added)
        if listed is None:
            return Completed(whole, _names(added))
        if listed == _digest(whole):
            self._note_compared(pack.connector, listed)
            return Completed(whole, _names(added), absent=())
        if added and listed == _digest(pack):
            self._note_compared(pack.connector, listed)
            return Completed(whole, _names(added), absent=_names(added))
        tools = await ask()
        self._note_compared(pack.connector, listed or _digest_of(tools))
        if evidence:
            return await self._compared(pack, release, added, tools, connect)
        # Nothing is proven about this server, so nothing is added to what it states.
        return Completed(pack, differences=tool_differences(pack, _named(tools)))

    def _note_compared(self, connector: str, digest: str) -> None:
        self._compared_with[connector] = digest, time.monotonic()

    async def _compared(
        self,
        pack: Any,
        release: str,
        added: tuple[Any, ...],
        tools: Sequence[Any],
        connect: Connect,
    ) -> Completed:
        served = _named(tools)
        known = {t["name"] for t in pack_tools(pack)} | set(_names(added))
        more = [tool for tool in tools if str(tool.name) not in known]
        refused = ""
        if more:
            try:
                new = await _entries(pack, more)
                _with_tools(pack, (*added, *new))
            except ValueError as fault:  # no list that is cut: none of the new ones
                refused = _refusal(pack.connector, fault)
            else:
                added = await self._keep(pack.connector, release, new, connect)
        whole = _with_tools(pack, added)
        names = _names(added)
        return Completed(
            whole,
            names,
            absent=tuple(sorted(set(names) - served)),
            differences=tool_differences(pack, served - set(names)),
            refused=refused,
        )

    def _of(self, pack: Any, release: str) -> tuple[Any, ...]:
        """The kept tools of this release that the pack does not state."""
        kept = self._kept.get(pack.connector, _NONE)
        if kept.release != release:
            return ()
        stated = {t["name"] for t in pack_tools(pack)}
        return tuple(tool for tool in kept.tools if tool.name not in stated)

    async def _loaded(self, connect: Connect) -> None:
        """Read every record once per pass, for all connectors together.

        A read that fails is a fault of the pass: without the records a pack would lose
        its added tools.
        """
        with self._lock:
            reading, first = self._reading, self._reading is None
            if reading is None:
                reading = self._reading = Future()
                # One who waits and is cancelled does not end the read of the others.
                reading.set_running_or_notify_cancel()
        if first:
            await self._load(reading, connect)
        await asyncio.wrap_future(reading)

    def _take(self, connector: str, record: _Record) -> None:
        """The newest version counts; another pass can have written during the read."""
        with self._lock:
            if record.version >= self._kept.get(connector, _NONE).version:
                self._kept[connector] = record

    async def _load(self, reading: Future[None], connect: Connect) -> None:
        try:
            client, graph = connect()
            with bind_session_graph(graph):
                rows = await _scan(client, graph)
            for row in rows:
                self._take(str(row.key), _readable(row))
        except BaseException as fault:
            self.read_again()
            reading.set_exception(
                fault if isinstance(fault, Exception) else _NotRead("cancelled")
            )
            raise
        reading.set_result(None)

    async def _keep(
        self, connector: str, release: str, tools: tuple[Any, ...], connect: Connect
    ) -> tuple[Any, ...]:
        """Write the record before the import, so the next start knows of the tools.

        The write names the version that it read. When another process was faster, its
        tools of the same release stay beside the new ones.
        """
        client, graph = connect()
        with bind_session_graph(graph):
            for _ in range(_TRIES):
                held = self._kept.get(connector, _NONE)
                record = _joined(held, release, tools)
                version = await _swap(client, graph, connector, record)
                if version is not None:
                    self._take(connector, replace(record, version=version))
                    return record.tools
                self._take(connector, await _held(client, graph, connector))
        raise ListedToolsMoved(connector)


def report_of(completed: Completed) -> dict[str, Any]:
    """What the surfaces of a connector say about the tools beside its pack."""
    differ = [str(row["tool"]) for row in completed.differences]
    report: dict[str, Any] = {
        "tools_added": list(completed.added),
        "tools_not_available_now": list(completed.absent or ()),
        "differs_from_pack": differ,
        "tools_not_added": completed.refused,
    }
    return {name: said for name, said in report.items() if said}


def _names(tools: Iterable[Any]) -> tuple[str, ...]:
    return tuple(sorted(tool.name for tool in tools))


def _named(tools: Iterable[Any]) -> set[str]:
    return {str(tool.name) for tool in tools}


def _refusal(connector: str, fault: ValueError) -> str:
    """Why the listed tools of a connector were not added; the pack is not affected."""
    named = getattr(fault, "code", None)
    said = str(fault) if named else f"LISTED_TOOLS_REFUSED: {connector}: {fault}"
    logger.warning("%s", said)
    return said


def _digest(pack: Any) -> str:
    return tools_digest(pack_tools(pack))


def _digest_of(tools: Iterable[Any]) -> str:
    """The digest of a list as the server gives it."""
    return tools_digest(
        [{"name": t.name, "description": t.description or ""} for t in tools]
    )


async def _entries(pack: Any, tools: Sequence[Any]) -> tuple[Any, ...]:
    """The tools as entries of a pack; each one counts as destructive.

    The release does not state them, so a claim that one only reads does not count. What
    makes a tool stricter, such as money, stays in its body.
    """

    if not tools:
        return ()
    kind = ToolArtifactKind()
    server = ServerIdentity(name=pack.connector, version=pack.server_package_version)
    found = await kind.list_entries(cast(Any, _Listed(tools)), server)
    for entry in found:
        kind.validate(entry)
    return tuple(_that_asks(entry) for entry in found)


class _Listed:
    """Gives the tools that a session has listed already."""

    def __init__(self, tools: Sequence[Any]) -> None:
        self._tools = tools

    async def list_tools(self) -> Sequence[Any]:
        return self._tools


def _that_asks(entry: Any) -> Any:
    annotations = entry.annotations.model_copy(
        update={
            "read_only_hint": False,
            "destructive_hint": True,
            "side_effects": "external_write",
            # The engine takes a hint of the server for a claim, never for proven.
            "declared_by": "mcp_hint",
        }
    )
    body = {**json.loads(entry.body), "origin": ORIGIN}
    return type(entry).model_validate(
        entry.model_dump(mode="json")
        | {
            "annotations": annotations.model_dump(mode="json", warnings=False),
            "body": _canonical(body).decode(),
        }
    )


def _with_tools(pack: Any, tools: Collection[Any]) -> Any:
    """``pack`` with these tools beside its own entries, which stay as they are."""

    if not tools:
        return pack
    archive = pack.archive
    size = len(archive.data) + sum(len(tool.body.encode()) for tool in tools)
    if size > delivered_pack.MAX_DOCUMENT_BYTES:
        raise ListedToolsTooLarge(
            pack.connector, size, delivered_pack.MAX_DOCUMENT_BYTES
        )
    stated = [_content(archive, entry) for entry in archive.entries]
    built = ConnectorPackArchiveBuilder.build(
        _content(archive, archive.server), [*stated, *map(_tool_content, tools)]
    )
    return dataclasses.replace(pack, archive=built)


def _content(archive: Any, entry: Any) -> Any:

    def section(part: Any) -> bytes | None:
        if part is None:
            return None
        return bytes(archive.data[part.offset : part.offset + part.length])

    return ConnectorPackEntryContent(
        kind=entry.kind,
        uri=entry.uri,
        name=entry.name,
        media_type=entry.media_type,
        body=section(entry.body) or b"",
        input_schema=section(entry.input_schema),
        output_schema=section(entry.output_schema),
        annotations=entry.annotations or PackAnnotations(),
        references=tuple(entry.references),
    )


def _tool_content(tool: Any) -> Any:

    document = json.loads(tool.body)
    output = document.get("output_schema")
    return ConnectorPackEntryContent(
        kind=PackEntryKind.TOOL,
        uri=tool.uri,
        name=tool.name,
        media_type=tool.media_type,
        body=tool.body.encode(),
        input_schema=_canonical(document["input_schema"]),
        output_schema=None if output is None else _canonical(output),
        annotations=tool.annotations,
    )


def _canonical(value: object) -> bytes:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=True
    ).encode()


def _packed(release: str, tools: Iterable[Any]) -> bytes:
    rows = [tool.model_dump(mode="json") for tool in tools]
    return zlib.compress(json.dumps({"release": release, "tools": rows}).encode())


def _readable(row: Any) -> _Record:
    """One record; a damaged one holds no tools, and the server lists them again."""

    version = int(row.version)
    try:
        reader = zlib.decompressobj()
        record = json.loads(reader.decompress(bytes(row.value), MAX_UNPACKED))
        tools = tuple(map(CapturedArtifact.model_validate, record["tools"]))
        return _Record(str(record["release"]), tools, version)
    except (ValueError, KeyError, TypeError, zlib.error) as damaged:
        logger.warning("a record of added tools is not readable: %s", damaged)
        return _Record(version=version)


def _joined(held: _Record, release: str, tools: Iterable[Any]) -> _Record:
    """``tools`` beside those that the record holds for the same release.

    What was added first stays: a tool that changed since is not taken over.
    """
    found: dict[str, Any] = {tool.uri: tool for tool in tools}
    if held.release == release:
        found |= {tool.uri: tool for tool in held.tools}
    ordered = tuple(found[uri] for uri in sorted(found))
    return _Record(release, ordered, held.version)


async def _swap(client: Any, graph: str, connector: str, record: _Record) -> int | None:
    """Write over the version that was read; ``None`` when there is a newer one."""

    op = {
        "namespace": NAMESPACE,
        "key": connector,
        "expected_version": record.version,
        "new": _packed(record.release, record.tools),
    }
    outcome = decode_kv_cas(await send_kv_cas(client, op, graph))
    return outcome.version if outcome.swapped else None


async def _held(client: Any, graph: str, connector: str) -> _Record:

    op = {"namespace": NAMESPACE, "key": connector}
    entry = decode_kv_get(await send_kv_get(client, op, graph))
    return _NONE if entry is None else _readable(entry)


async def _scan(client: Any, graph: str) -> list[Any]:

    rows: list[Any] = []
    op: dict[str, Any] = {"namespace": NAMESPACE, "prefix": "", "limit": _PAGE}
    for _ in range(_MAX_PAGES):
        page = decode_kv_scan(await send_kv_scan(client, op, graph))
        rows.extend(page.entries)
        if page.next_cursor is None:
            return rows
        op = {**op, "cursor": page.next_cursor}
    raise RuntimeError("the records of the added tools exceed the page bound")
