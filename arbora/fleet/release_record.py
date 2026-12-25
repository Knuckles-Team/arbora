"""Record a connector release from the public package index (ARBORA-HOST-R037).

A connector's integrity pin is the digest set of one published release. Arbora
does not wait for a release job to post it: when it onboards a connector
version it reads that version's JSON metadata from the package index, downloads
the wheel, checks the wheel's sha256 against the index, computes the wheel
content digest with the connector SDK's own ``wheel_release_evidence``, and
writes one sealed engine ``Release`` record through ``RecordRelease``. The
record names the release's source commit: the wheel's own METADATA names it
(``Commit`` Project-URL), the engine indexes that commit first, and a wheel
whose source commit cannot be determined is refused ``RELEASE_SOURCE_UNKNOWN``
and never recorded headless (ARBORA-HOST-R037.1). The runner then verifies the
connector it runs against that record (``SCION-CONNECTOR-CONTROL-R650.1.3``).

No credential, endpoint or key takes part. The index serves each file's sha256
over TLS and the record is create-only, so a version's pin cannot be replaced.
"""

from __future__ import annotations

import asyncio
import functools
import hashlib
import logging
import re
import ssl
import tempfile
import zipfile
from collections.abc import Awaitable, Callable, Collection, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, cast
from urllib.parse import urlsplit

import httpx
from scion_sdk.artifacts.delivered_pack import (
    DeliveredPackError,
    wheel_pack_document,
    wheel_pack_pins,
)
from scion_sdk.manifest.release_digest import (
    ReleaseDigestError,
    ReleaseEvidence,
    wheel_release_evidence,
)
from scion_sdk.ports.release_pins import ReleasePins

from arbora.fleet.server_registry import note_record_refusal

logger = logging.getLogger(__name__)

__all__ = [
    "PACKAGE_INDEX",
    "PackageIndex",
    "PublishedRelease",
    "ReleaseRecordRefused",
    "ReleaseRecorder",
    "SourceCommit",
    "SourceIndexer",
    "release_request",
    "source_commit",
]

#: The public package index's JSON metadata root.
PACKAGE_INDEX = "https://pypi.org/pypi"
#: The largest wheel arbora downloads to hash.
MAX_WHEEL_BYTES = 256 * 1024 * 1024
#: How long a read waits for others to join it.
GATHER_READS_S = 0.02
_LOOPBACK = frozenset({"127.0.0.1", "localhost", "::1"})
_HEX = re.compile(r"[0-9a-f]{64}\Z")
#: The words of a refusal can hold names out of a wheel.
_MAX_DETAIL = 300
#: A git commit digest: 40 (SHA-1) or 64 (SHA-256) lowercase hex characters.
_COMMIT = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
#: One ``Project-URL: <label>, <value>`` line of a wheel's METADATA.
_PROJECT_URL = re.compile(r"^Project-URL:[ \t]*([^,]+),[ \t]*(.+)$", re.MULTILINE)


class ReleaseRecordRefused(RuntimeError):
    """A release could not be recorded; ``code`` is the stable reason.

    ``detail`` says in words what does not fit, for the status (ARBORA-HOST-R037.7).
    """

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(code)
        self.code = code
        self.detail = detail[:_MAX_DETAIL]

    @property
    def text(self) -> str:
        return ": ".join(filter(None, (self.code, self.detail)))

    @property
    def report(self) -> dict[str, str]:
        told = {"detail": self.detail} if self.detail else {}
        return {"state": "not_recorded", "code": self.code, **told}


@dataclass(frozen=True, slots=True)
class PublishedRelease:
    """What the package index publishes for one distribution version."""

    wheel_url: str
    wheel_sha256: str
    sdist_sha256: str | None
    published_at: int


@dataclass(frozen=True, slots=True)
class SourceCommit:
    """The source commit one wheel's own METADATA names (ARBORA-HOST-R037.1).

    ``digest`` is the 40 or 64 lowercase hex commit the ``Commit`` Project-URL
    (``<Source>/commit/<digest>``) names; ``repository`` is the ``Source``
    Project-URL; ``tag`` is the tag the ``Tag`` Project-URL
    (``<Source>/releases/tag/<tag>``) names, empty when the wheel has none; ``timestamp_ms`` is the
    release's publish time in milliseconds — the wheel names no commit time,
    so the index's upload time stands in for the engine's ``IndexCommit``
    timestamp.
    """

    digest: str
    repository: str
    tag: str
    timestamp_ms: int


def _project_urls(metadata: str) -> dict[str, list[str]]:
    entries: dict[str, list[str]] = {}
    for match in _PROJECT_URL.finditer(metadata):
        entries.setdefault(match.group(1).strip().lower(), []).append(
            match.group(2).strip()
        )
    return entries


def source_commit(metadata: str, published_at: int) -> SourceCommit:
    """The source commit a wheel's METADATA names; anything else refuses.

    The index only accepts a Project-URL whose value is a URL, so the wheel
    carries exactly one ``Source`` (the repository), exactly one ``Commit``
    equal to ``<Source>/commit/<digest>`` with a 40 or 64 lowercase hex
    digest, and optionally a ``Tag`` equal to ``<Source>/releases/tag/<tag>``.
    A missing, malformed, foreign or ambiguous entry refuses
    ``RELEASE_SOURCE_UNKNOWN`` -- a release is never recorded headless.
    """
    entries = _project_urls(metadata)
    commits = entries.get("commit", [])
    sources = entries.get("source", [])
    tags = entries.get("tag", [])
    if len(commits) != 1 or len(sources) != 1 or len(tags) > 1:
        raise ReleaseRecordRefused("RELEASE_SOURCE_UNKNOWN")
    repository = sources[0]
    return SourceCommit(
        digest=_commit_digest(commits[0], repository),
        repository=repository,
        tag=_tag_name(tags, repository),
        timestamp_ms=published_at * 1000,
    )


def _commit_digest(commit_url: str, repository: str) -> str:
    """The digest of ``<repository>/commit/<digest>``; anything else refuses."""
    prefix, separator, digest = commit_url.rpartition("/commit/")
    if not separator or prefix != repository or not _COMMIT.fullmatch(digest):
        raise ReleaseRecordRefused("RELEASE_SOURCE_UNKNOWN")
    return digest


def _tag_name(tags: list[str], repository: str) -> str:
    """The tag of ``<repository>/releases/tag/<tag>``, or empty when absent."""
    if not tags:
        return ""
    tag_prefix = f"{repository}/releases/tag/"
    if not tags[0].startswith(tag_prefix) or len(tags[0]) == len(tag_prefix):
        raise ReleaseRecordRefused("RELEASE_SOURCE_UNKNOWN")
    return tags[0][len(tag_prefix) :]


def _wheel_metadata(wheel: Path) -> str:
    """The METADATA of one downloaded wheel; a wheel without it is invalid."""
    with zipfile.ZipFile(wheel) as archive:
        for name in archive.namelist():
            if name.endswith(".dist-info/METADATA"):
                return archive.read(name).decode("utf-8", errors="replace")
    raise ReleaseRecordRefused("RELEASE_WHEEL_INVALID")


def _pack_pins(wheel: Path) -> Any:
    """The digest of the wheel's pack; a pack at fault refuses under its own code."""
    try:
        return wheel_pack_pins(wheel)
    except DeliveredPackError as fault:
        detail = str(fault).removeprefix(f"{fault.code}: ")
        raise ReleaseRecordRefused(fault.code, detail) from None


def _normalised(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _published_at(value: object) -> int:
    try:
        return int(
            datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
        )
    except ValueError:
        raise ReleaseRecordRefused("RELEASE_INDEX_INCOMPLETE") from None


def _file_digest(entry: Mapping[str, Any]) -> str:
    digest = (entry.get("digests") or {}).get("sha256")
    if not isinstance(digest, str) or not _HEX.fullmatch(digest):
        raise ReleaseRecordRefused("RELEASE_INDEX_INCOMPLETE")
    return digest


def _files(document: Mapping[str, Any], kind: str) -> list[Mapping[str, Any]]:
    entries = document.get("urls") or ()
    return [
        f for f in entries if isinstance(f, Mapping) and f.get("packagetype") == kind
    ]


def _unique_files(
    document: Mapping[str, Any],
) -> tuple[Mapping[str, Any], Mapping[str, Any] | None]:
    """The one wheel and at most one sdist of an index document; anything else refuses."""
    wheels, sdists = _files(document, "bdist_wheel"), _files(document, "sdist")
    if len(wheels) != 1 or len(sdists) > 1:
        raise ReleaseRecordRefused("RELEASE_INDEX_INCOMPLETE")
    if any(f.get("yanked") for f in (*wheels, *sdists)):
        raise ReleaseRecordRefused("RELEASE_INDEX_INCOMPLETE")
    return wheels[0], (sdists[0] if sdists else None)


def parse_index_release(document: Mapping[str, Any]) -> PublishedRelease:
    """The wheel and sdist digests of one index JSON document; ambiguity refuses."""
    wheel, sdist = _unique_files(document)
    url = wheel.get("url")
    if not isinstance(url, str):
        raise ReleaseRecordRefused("RELEASE_INDEX_INCOMPLETE")
    return PublishedRelease(
        wheel_url=url,
        wheel_sha256=_file_digest(wheel),
        sdist_sha256=_file_digest(sdist) if sdist is not None else None,
        published_at=_published_at(wheel.get("upload_time_iso_8601")),
    )


@functools.cache
def _trust() -> ssl.SSLContext:
    """The certificates of every index request; reading them costs more than a request."""
    return httpx.create_ssl_context()


@dataclass(frozen=True, slots=True)
class PackageIndex:
    """The package index's JSON metadata and file downloads, over TLS."""

    base_url: str = PACKAGE_INDEX
    timeout_seconds: float = 30.0

    def _http(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(timeout=self.timeout_seconds, verify=_trust())

    def _origin_allowed(self, url: str) -> bool:
        parts = urlsplit(url)
        if parts.scheme == "https":
            return True
        return parts.scheme == "http" and parts.hostname in _LOOPBACK

    @classmethod
    def on_loopback(cls, base_url: str) -> PackageIndex:
        """The index of a release that is not published yet, for the sandbox only.

        Any address that is not plain http on loopback refuses, so this never
        points a recorder at another remote index (ARBORA-DEPLOY-R019.13).
        """
        parts = urlsplit(base_url)
        if parts.scheme != "http" or parts.hostname not in _LOOPBACK:
            raise ReleaseRecordRefused("RELEASE_INDEX_NOT_LOOPBACK")
        return cls(base_url)

    async def release(self, distribution: str, version: str) -> PublishedRelease:
        """The index's published files for one exact distribution version."""
        if not self._origin_allowed(self.base_url):
            raise ReleaseRecordRefused("RELEASE_INDEX_UNAVAILABLE")
        url = f"{self.base_url.rstrip('/')}/{distribution}/{version}/json"
        try:
            async with self._http() as http:
                response = await http.get(url)
                response.raise_for_status()
                document = response.json()
        except (httpx.HTTPError, ValueError):
            raise ReleaseRecordRefused("RELEASE_INDEX_UNAVAILABLE") from None
        if not isinstance(document, Mapping):
            raise ReleaseRecordRefused("RELEASE_INDEX_INCOMPLETE")
        return parse_index_release(document)

    async def download_wheel(self, release: PublishedRelease, target: Path) -> None:
        """Download the wheel to ``target``; a digest other than the index's refuses."""
        if not self._origin_allowed(release.wheel_url):
            raise ReleaseRecordRefused("RELEASE_INDEX_INCOMPLETE")
        digest, size = hashlib.sha256(), 0
        try:
            async with self._http() as http:
                async with http.stream("GET", release.wheel_url) as response:
                    response.raise_for_status()
                    with target.open("wb") as out:
                        async for chunk in response.aiter_bytes():
                            size += len(chunk)
                            if size > MAX_WHEEL_BYTES:
                                raise ReleaseRecordRefused("RELEASE_INDEX_INCOMPLETE")
                            digest.update(chunk)
                            out.write(chunk)
        except httpx.HTTPError:
            raise ReleaseRecordRefused("RELEASE_INDEX_UNAVAILABLE") from None
        if digest.hexdigest() != release.wheel_sha256:
            raise ReleaseRecordRefused("RELEASE_INDEX_DIGEST_MISMATCH")


def release_request(
    evidence: ReleaseEvidence,
    release: PublishedRelease,
    source: SourceCommit,
    pack_pins: Collection[str] = (),
) -> dict[str, Any]:
    """The engine ``RecordRelease`` request for one indexed release.

    ``artifact_digests`` are the strings ``connector-release-digest`` prints:
    ``sha256:`` for the wheel and the sdist, ``content-sha256:`` for the wheel content
    digest and the ``pack_pins`` of the finished pack in the wheel. ``changeset_head`` is the source commit the wheel's METADATA
    names and the engine indexed before the write; ``git_ref`` is the wheel's
    ``Tag`` Project-URL when it has one.
    """
    digests = {f"sha256:{release.wheel_sha256}", evidence.pin, *pack_pins}
    if release.sdist_sha256 is not None:
        digests.add(f"sha256:{release.sdist_sha256}")
    return {
        "repo": evidence.distribution,
        "version": evidence.version,
        "git_ref": source.tag,
        "changeset_head": source.digest,
        "artifact_digests": sorted(digests),
        "published_at": release.published_at,
    }


class ReleaseReads:
    """Reads the recorded releases that are asked for together in one request.

    A start asks for the release of every connector at about the same time, and each
    request costs the engine a view of the whole graph (ARBORA-HOST-R037.5).
    """

    def __init__(self) -> None:
        self._open: dict[tuple[Any, str], tuple[set[str], asyncio.Task[Any]]] = {}

    async def read(self, client: Any, graph: str, node_id: str) -> bytes | None:
        """The stored properties of one node; ``None`` when the engine has no such node."""
        key = (asyncio.get_running_loop(), graph)
        if key not in self._open:
            nodes: set[str] = set()
            self._open[key] = (nodes, asyncio.create_task(self._send(client, key)))
        nodes, answer = self._open[key]
        nodes.add(node_id)
        # A caller that gives up does not take the answer from the others.
        found = await asyncio.shield(answer)
        if node_id not in found:
            raise ReleaseRecordRefused("RELEASE_RECORD_UNREADABLE")
        return found[node_id]

    async def _send(self, client: Any, key: tuple[Any, str]) -> dict[str, bytes | None]:
        from medulla.generated.graph import (
            decode_get_node_properties_batch,
            send_get_node_properties_batch,
        )

        await asyncio.sleep(GATHER_READS_S)
        nodes, _task = self._open.pop(key)
        answer = await send_get_node_properties_batch(
            client, {"node_ids": sorted(nodes)}, key[1]
        )
        return dict(decode_get_node_properties_batch(answer))


class RecordedPins(ReleasePins):
    """The digests the engine recorded for a release; no record is not a broken one.

    Only a node that is not there reads as "no record". A node of another type or a
    record that can not be read raises, so the proof refuses (ARBORA-HOST-R037.4).
    """

    def __init__(self, client: Any, graph: str, reads: ReleaseReads) -> None:
        self._client = client
        self._graph = graph
        self._reads = reads

    async def pinned_digests(self, distribution: str, version: str) -> frozenset[str]:
        import msgpack
        from scion_sdk.runner.release_pins import release_digests, release_node_id

        node_id = release_node_id(distribution, version)
        stored = await self._reads.read(self._client, self._graph, node_id)
        if stored is None:
            return frozenset()
        body: Any = msgpack.unpackb(stored, raw=False)
        digests = (
            release_digests(body.get("release_record"))
            if body.get("type") == "Release"
            else None
        )
        if not digests:
            raise ReleaseRecordRefused("RELEASE_RECORD_UNREADABLE")
        return digests


RecordSender = Callable[[dict[str, Any]], Awaitable[Any]]
#: Indexes the source commit one wheel names before ``RecordRelease`` names it.
SourceIndexer = Callable[[SourceCommit], Awaitable[Any]]


_Release = tuple[str, str]
#: How the engine refuses a release that somebody wrote since it looked.
_WRITTEN_MEANWHILE = "RELEASE_SEALED"


def _key(served: ReleaseEvidence) -> _Release:
    return _normalised(served.distribution), served.version


@dataclass(slots=True)
class CheckedRelease:
    """A published release that arbora has read and the engine does not hold yet."""

    evidence: ReleaseEvidence
    source: SourceCommit
    request: dict[str, Any]
    #: The connectors whose proof rests on it.
    connectors: set[str] = field(default_factory=set)

    @property
    def node(self) -> str:
        return f"release:{self.evidence.distribution}:{self.evidence.version}"


@dataclass(slots=True)
class ReleaseRecorder:
    """Record each connector version once from the package index.

    ``record`` is called by onboarding with the distribution and version a
    connector serves at ``connector://release``. A version already recorded in
    this process is not fetched again; the engine itself replays an identical
    record and refuses a different one. The release is recorded against its
    source commit: ``source_index`` indexes the commit the wheel's METADATA
    names through the real engine before ``RecordRelease`` names it, and a
    wheel whose source commit cannot be determined refuses
    ``RELEASE_SOURCE_UNKNOWN`` — no release is ever recorded headless.
    """

    index: PackageIndex = field(default_factory=PackageIndex)
    recorded: dict[tuple[str, str], str] = field(default_factory=dict)
    #: Checked releases that the engine is still to record (ARBORA-HOST-R037.4).
    pending: dict[tuple[str, str], CheckedRelease] = field(default_factory=dict)
    #: Set when a release became pending since they were last recorded.
    waiting: bool = False
    reads: ReleaseReads = field(default_factory=ReleaseReads)
    #: The work on one release that several connectors wait for (ARBORA-HOST-R037.6).
    running: dict[tuple[Any, ...], asyncio.Task[Any]] = field(default_factory=dict)

    async def _once(self, work: str, key: _Release, start: Callable[[], Any]) -> Any:
        """The answer of the one ``work`` for a release that runs now, or of a new one."""
        place = (asyncio.get_running_loop(), work, key)
        task = self.running.get(place)
        if task is None:
            task = self.running[place] = asyncio.ensure_future(start())
            task.add_done_callback(functools.partial(self._ended, place))
        # A connector that gives up does not take the answer from the others.
        return await asyncio.shield(task)

    def _ended(self, place: tuple[Any, ...], task: asyncio.Task[Any]) -> None:
        self.running.pop(place, None)
        if not task.cancelled():
            task.exception()  # read here, also when nobody waits any more

    async def check(self, served: ReleaseEvidence, connector: str) -> frozenset[str]:
        """The digests of the published release; none when it can not be recorded.

        Nothing is written: the release stays pending until ``store``.
        """
        key = _key(served)
        try:
            release = self.pending.get(key) or await self._published(served)
        except ReleaseRecordRefused as refused:
            _not_recorded(served, refused)
            note_record_refusal(connector, refused.text)
            return frozenset()
        note_record_refusal(connector)
        release = self.pending.setdefault(key, release)
        release.connectors.add(connector)
        self.waiting = True
        return frozenset(release.request["artifact_digests"])

    async def store(
        self, release: CheckedRelease, send: RecordSender, source_index: SourceIndexer
    ) -> None:
        """Write one checked release; the engine refuses with ``ReleaseRecordRefused``."""
        await source_index(release.source)
        await _written(release.request, send)
        served = release.evidence
        self.recorded[_key(served)] = release.node
        self.forget(release)

    def forget(self, release: CheckedRelease) -> None:
        """The engine holds a record of this release; nothing is left to write."""
        served = release.evidence
        self.pending.pop(_key(served), None)

    async def pack_document(self, served: ReleaseEvidence) -> bytes | None:
        """The finished pack in the published wheel; ``None`` when it holds none.

        Whoever takes it compares it with the record of the release.
        """
        release = await self.index.release(served.distribution, served.version)
        with tempfile.TemporaryDirectory(prefix="arbora-release-") as directory:
            wheel = Path(directory) / "connector.whl"
            await self.index.download_wheel(release, wheel)
            return await asyncio.to_thread(wheel_pack_document, wheel)

    def checked_digests(self, served: ReleaseEvidence) -> frozenset[str]:
        """The digests of a release that this process has read from the index."""
        found = self.pending.get((_normalised(served.distribution), served.version))
        return frozenset(found.request["artifact_digests"]) if found else frozenset()

    async def _published(self, served: ReleaseEvidence) -> CheckedRelease:
        """The release of the package index; a wheel is fetched once for all who ask."""
        return cast(
            "CheckedRelease",
            await self._once(
                "fetch", _key(served), functools.partial(self._fetched, served)
            ),
        )

    async def _fetched(self, served: ReleaseEvidence) -> CheckedRelease:
        """Read the release from the package index and check its wheel."""
        release = await self.index.release(served.distribution, served.version)
        with tempfile.TemporaryDirectory(prefix="arbora-release-") as directory:
            wheel = Path(directory) / "connector.whl"
            await self.index.download_wheel(release, wheel)
            try:
                evidence = wheel_release_evidence(wheel)
                source = source_commit(_wheel_metadata(wheel), release.published_at)
                pack_pins = await asyncio.to_thread(_pack_pins, wheel)
            except ReleaseDigestError:
                raise ReleaseRecordRefused("RELEASE_WHEEL_INVALID") from None
        key = _key(served)
        if (_normalised(evidence.distribution), evidence.version) != key:
            raise ReleaseRecordRefused("RELEASE_WHEEL_INVALID")
        return CheckedRelease(
            evidence, source, release_request(evidence, release, source, pack_pins)
        )

    async def record(
        self, served: ReleaseEvidence, send: RecordSender, source_index: SourceIndexer
    ) -> Mapping[str, Any]:
        """Record ``served``'s release; return the report surface of the attempt.

        Connectors that serve the same release at one moment share one attempt.
        """
        key = _key(served)
        if key in self.recorded:
            return {"state": "recorded", "release": self.recorded[key]}
        attempt = functools.partial(self._attempt, served, send, source_index)
        return cast("Mapping[str, Any]", await self._once("record", key, attempt))

    async def _attempt(
        self, served: ReleaseEvidence, send: RecordSender, source_index: SourceIndexer
    ) -> Mapping[str, Any]:
        try:
            release = await self._published(served)
            await self.store(release, send, source_index)
        except ReleaseRecordRefused as refused:
            _not_recorded(served, refused)
            return refused.report
        return {"state": "recorded", "release": release.node}


async def _written(request: dict[str, Any], send: RecordSender) -> None:
    """Send one release, also when another arbora writes it at the same moment.

    The engine then refuses the later write without a look at its content. Asked again,
    it compares: the same release is done, another one is ``RELEASE_VERSION_TAKEN``.
    """
    try:
        await send(request)
    except ReleaseRecordRefused as refused:
        if refused.code != _WRITTEN_MEANWHILE:
            raise
        await send(request)


def _not_recorded(served: ReleaseEvidence, refused: ReleaseRecordRefused) -> None:
    logger.warning(
        "%s %s: release not recorded: %s",
        served.distribution,
        served.version,
        refused.text,
    )
