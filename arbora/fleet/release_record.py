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

import hashlib
import logging
import re
import tempfile
import zipfile
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
from scion_sdk.manifest.release_digest import (
    ReleaseDigestError,
    ReleaseEvidence,
    wheel_release_evidence,
)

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
_LOOPBACK = frozenset({"127.0.0.1", "localhost", "::1"})
_HEX = re.compile(r"[0-9a-f]{64}\Z")
#: A git commit digest: 40 (SHA-1) or 64 (SHA-256) lowercase hex characters.
_COMMIT = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
#: One ``Project-URL: <label>, <value>`` line of a wheel's METADATA.
_PROJECT_URL = re.compile(r"^Project-URL:[ \t]*([^,]+),[ \t]*(.+)$", re.MULTILINE)


class ReleaseRecordRefused(RuntimeError):
    """A release could not be recorded; ``code`` is the stable reason."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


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


@dataclass(frozen=True, slots=True)
class PackageIndex:
    """The package index's JSON metadata and file downloads, over TLS."""

    base_url: str = PACKAGE_INDEX
    timeout_seconds: float = 30.0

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
            async with httpx.AsyncClient(timeout=self.timeout_seconds) as http:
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
            async with httpx.AsyncClient(timeout=self.timeout_seconds) as http:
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
    evidence: ReleaseEvidence, release: PublishedRelease, source: SourceCommit
) -> dict[str, Any]:
    """The engine ``RecordRelease`` request for one indexed release.

    ``artifact_digests`` are the strings ``connector-release-digest`` prints:
    ``sha256:`` for the wheel and the sdist and ``content-sha256:`` for the wheel
    content digest. ``changeset_head`` is the source commit the wheel's METADATA
    names and the engine indexed before the write; ``git_ref`` is the wheel's
    ``Tag`` Project-URL when it has one.
    """
    digests = {f"sha256:{release.wheel_sha256}", evidence.pin}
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


RecordSender = Callable[[dict[str, Any]], Awaitable[Any]]
#: Indexes the source commit one wheel names before ``RecordRelease`` names it.
SourceIndexer = Callable[[SourceCommit], Awaitable[Any]]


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

    async def record(
        self, served: ReleaseEvidence, send: RecordSender, source_index: SourceIndexer
    ) -> Mapping[str, Any]:
        """Record ``served``'s release; return the report surface of the attempt."""
        key = (_normalised(served.distribution), served.version)
        if key in self.recorded:
            return {"state": "recorded", "release": self.recorded[key]}
        try:
            release = await self.index.release(served.distribution, served.version)
            with tempfile.TemporaryDirectory(prefix="arbora-release-") as directory:
                wheel = Path(directory) / "connector.whl"
                await self.index.download_wheel(release, wheel)
                try:
                    evidence = wheel_release_evidence(wheel)
                    source = source_commit(
                        _wheel_metadata(wheel),
                        release.published_at,
                    )
                except ReleaseDigestError:
                    raise ReleaseRecordRefused("RELEASE_WHEEL_INVALID") from None
            if (_normalised(evidence.distribution), evidence.version) != key:
                raise ReleaseRecordRefused("RELEASE_WHEEL_INVALID")
            await source_index(source)
            await send(release_request(evidence, release, source))
        except ReleaseRecordRefused as refused:
            logger.warning(
                "%s %s: release not recorded: %s",
                served.distribution,
                served.version,
                refused.code,
            )
            return {"state": "not_recorded", "code": refused.code}
        node = f"release:{evidence.distribution}:{evidence.version}"
        self.recorded[key] = node
        return {"state": "recorded", "release": node}
