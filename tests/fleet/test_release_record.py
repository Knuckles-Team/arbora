# ruff: noqa: F811
"""Arbora records a connector release from the package index (ARBORA-HOST-R037)."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import dataclasses
import hashlib
import json
import threading
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import msgpack
import pytest
from medulla import EngineResponseError
from scion_sdk.manifest.release_digest import (
    ReleaseDigestError,
    installed_release_evidence,
    wheel_release_evidence,
)
from scion_sdk.runner.errors import ReleaseVerificationError
from scion_sdk.runner.provisioning import verify_release
from scion_sdk.runner.release_pins import MedullaReleasePins

from arbora.fleet.onboarding_capture import FleetEndpoint
from arbora.fleet.release_record import (
    PackageIndex,
    ReleaseReads,
    ReleaseRecorder,
    ReleaseRecordRefused,
)
from tests.fleet.test_fleet_onboarding import (
    _HEAD_CATALOG,
    ALPHA,
    GRAPH,
    _head_digest,
    _onboarding,
    _run_in_session,
    eg,  # noqa: F401
)

DISTRIBUTION = "fakeconn-mcp"
VERSION = "1.2.3"
SDIST = b"sdist bytes"
#: The source commit the fixture wheel's METADATA names (ARBORA-HOST-R037.1).
SOURCE_COMMIT = hashlib.sha256(b"fakeconn source commit").hexdigest()
SOURCE_URL = "https://github.com/acme/fakeconn-mcp"


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _commit_project_url(commit: str | None) -> str:
    """The METADATA line the wheel's ``Commit`` Project-URL adds; ``None`` adds none."""
    if commit is None:
        return ""
    return (
        f"Project-URL: Source, {SOURCE_URL}\n"
        f"Project-URL: Commit, {SOURCE_URL}/commit/{commit}\n"
    )


def build_wheel(
    directory: Path,
    body: bytes = b"VALUE = 1\n",
    commit: str | None = SOURCE_COMMIT,
) -> Path:
    """A real wheel: package, metadata and a ``RECORD`` with every file's hash.

    ``commit`` is the ``Commit`` Project-URL the wheel's METADATA names;
    ``None`` builds a wheel whose source commit cannot be determined
    (ARBORA-HOST-R037.1 refuses such a release).
    """
    info = f"fakeconn_mcp-{VERSION}.dist-info"
    metadata = (
        f"Metadata-Version: 2.1\nName: {DISTRIBUTION}\nVersion: {VERSION}\n"
        + _commit_project_url(commit)
    )
    files = {
        "fakeconn/__init__.py": body,
        f"{info}/METADATA": metadata.encode(),
        f"{info}/WHEEL": b"Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
    }
    record = "".join(
        f"{name},sha256={_b64(hashlib.sha256(data).digest())},{len(data)}\n"
        for name, data in files.items()
    )
    files[f"{info}/RECORD"] = (record + f"{info}/RECORD,,\n").encode()
    wheel = directory / f"fakeconn_mcp-{VERSION}-py3-none-any.whl"
    with zipfile.ZipFile(wheel, "w") as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return wheel


class FakeIndex:
    """A loopback package index serving one release's JSON and its wheel."""

    def __init__(self, wheel: Path, *, index_wheel_digest: str | None = None) -> None:
        self.wheel = wheel
        self.hits: list[str] = []
        wheel_digest = (
            index_wheel_digest or hashlib.sha256(wheel.read_bytes()).hexdigest()
        )
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                outer.hits.append(self.path)
                if self.path == f"/pypi/{DISTRIBUTION}/{VERSION}/json":
                    base = f"http://127.0.0.1:{outer.port}"
                    body = json.dumps(
                        {
                            "urls": [
                                {
                                    "packagetype": "bdist_wheel",
                                    "url": f"{base}/files/{wheel.name}",
                                    "digests": {"sha256": wheel_digest},
                                    "upload_time_iso_8601": "2026-11-27T20:15:53.123456Z",
                                },
                                {
                                    "packagetype": "sdist",
                                    "url": f"{base}/files/sdist.tar.gz",
                                    "digests": {
                                        "sha256": hashlib.sha256(SDIST).hexdigest()
                                    },
                                    "upload_time_iso_8601": "2026-11-27T20:15:50.000000Z",
                                },
                            ]
                        }
                    ).encode()
                elif self.path == f"/files/{wheel.name}":
                    body = wheel.read_bytes()
                else:
                    self.send_error(404)
                    return
                self.send_response(200)
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_args: Any) -> None:
                return

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/pypi"


@contextmanager
def serving(index: FakeIndex) -> Iterator[FakeIndex]:
    thread = threading.Thread(target=index.server.serve_forever, daemon=True)
    thread.start()
    try:
        yield index
    finally:
        index.server.shutdown()
        index.server.server_close()


def install(wheel: Path, site: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Install the wheel the way an installer does: unpack it into a site directory."""
    with zipfile.ZipFile(wheel) as archive:
        archive.extractall(site)
    monkeypatch.syspath_prepend(str(site))


def _refuse_unindexed_head(release: Any, indexed: set[str]) -> None:
    """The pinned engine refuses a release whose ``changeset_head`` it has not
    indexed, empty or otherwise (ARBORA-HOST-R037.1)."""
    if (release.get("changeset_head") or "") not in indexed:
        raise EngineResponseError("RELEASE_HEAD_UNKNOWN")


def engine_records(eg: Any) -> dict[str, dict[str, Any]]:
    """Give the fake engine the engine's own ``Release`` node shape and read answer."""
    nodes: dict[str, dict[str, Any]] = {}
    indexed: set[str] = set()

    def index_repository(params: Any, _key: Any) -> Any:
        scope = params.get("scope") or {}
        indexed.update(commit["digest"] for commit in scope.get("commits") or ())
        return {"nodes": [], "files_parsed": 0}

    def record(params: Any, _key: Any) -> Any:
        release = params["release"]
        _refuse_unindexed_head(release, indexed)
        node_id = f"release:{release['repo']}:{release['version']}"
        body = json.dumps(release, sort_keys=True)
        stored = nodes.get(node_id)
        if stored is not None and stored["release_record"] != body:
            raise EngineResponseError("RELEASE_VERSION_TAKEN")
        nodes[node_id] = {"type": "Release", "release_record": body}
        return {"node_id": node_id}

    def read(params: Any, _key: Any) -> Any:
        return msgpack.packb(nodes.get(params["node_id"]))

    def read_several(params: Any, _key: Any) -> Any:
        return [
            (node_id, msgpack.packb(nodes[node_id]) if node_id in nodes else None)
            for node_id in params["node_ids"]
        ]

    eg._on_IndexRepository = index_repository
    eg._on_RecordRelease = record
    eg._on_GetNodeProperties = read
    eg._on_GetNodePropertiesBatch = read_several
    return nodes


async def served_session(distribution: str) -> Any:
    """What the connector's server serves at ``connector://release``."""
    try:
        evidence = installed_release_evidence(distribution)
    except ReleaseDigestError:
        resources: list[Any] = []  # the server serves nothing for a tampered install
        body = ""
    else:
        resources = [SimpleNamespace(uri="connector://release")]
        body = json.dumps(
            {
                "distribution": evidence.distribution,
                "version": evidence.version,
                "content_sha256": evidence.content_sha256,
            }
        )

    class Session:
        async def list_resources(self) -> list[Any]:
            return resources

        async def read_resource(self, _uri: str) -> str:
            return body

    return Session()


@contextlib.asynccontextmanager
async def served_release_session(_endpoint: FleetEndpoint, *, auth: Any) -> Any:
    """The session onboarding opens to the connector: it serves the installed wheel's release."""
    del auth
    yield await served_session(DISTRIBUTION)


class SpyRecorder:
    """Keeps what the recorder reported, which the refusal alone does not carry."""

    def __init__(self, inner: ReleaseRecorder) -> None:
        self.inner = inner
        self.reports: list[Any] = []
        self.reads = inner.reads

    async def record(self, served: Any, send: Any, source_index: Any) -> Any:
        report = await self.inner.record(served, send, source_index)
        self.reports.append(report)
        return report


def onboard(eg: Any, index: Any) -> Any:
    """One whole onboarding pass of an already-imported pack, which records the release.

    Returns what the recorder reported; a connector the gate refuses raises.
    """
    digest = asyncio.run(_head_digest(ALPHA, _HEAD_CATALOG))
    eg.heads["alpha-mcp"] = (_HEAD_CATALOG, digest)
    spy = SpyRecorder(ReleaseRecorder(PackageIndex(index.url)))
    onboarding = dataclasses.replace(
        _onboarding(eg), release_recorder=spy, release_session=served_release_session
    )
    _run_in_session(onboarding.onboard(ALPHA, auth=None))
    return spy.reports[-1]


def refused(eg: Any, index: Any) -> tuple[Any, str]:
    """The recording and the typed refusal of a pass whose release cannot be admitted."""
    digest = asyncio.run(_head_digest(ALPHA, _HEAD_CATALOG))
    eg.heads["alpha-mcp"] = (_HEAD_CATALOG, digest)
    spy = SpyRecorder(ReleaseRecorder(PackageIndex(index.url)))
    onboarding = dataclasses.replace(
        _onboarding(eg), release_recorder=spy, release_session=served_release_session
    )
    with pytest.raises(ReleaseVerificationError) as refusal:
        _run_in_session(onboarding.onboard(ALPHA, auth=None))
    assert onboarding.surfaces[ALPHA.name]["onboarding_state"] == "release_refused"
    return spy.reports[-1], refusal.value.code


def _assert_the_record_names_its_indexed_commit(
    eg: Any, stored: dict[str, Any]
) -> None:
    """The record names the wheel's own source commit, indexed before the write."""
    assert stored["changeset_head"] == SOURCE_COMMIT
    assert stored["git_ref"] == ""  # the fixture wheel names no tag
    writes = [c[0] for c in eg.calls if c[0] in ("IndexRepository", "RecordRelease")]
    # Each pass indexes the wheel's commit before RecordRelease names it; the
    # second pass records again with its own recorder and the engine replays
    # the identical record.
    assert writes == ["IndexRepository", "RecordRelease"] * 2  # index before record
    indexed = next(c[2] for c in eg.calls if c[0] == "IndexRepository")
    assert [commit["digest"] for commit in indexed["scope"]["commits"]] == [
        SOURCE_COMMIT
    ]


@pytest.mark.real_release_gate
@pytest.mark.spec("ARBORA-HOST-R037.1")
def test_onboarding_records_the_release_from_the_index_and_the_runner_accepts(
    eg: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    wheel = build_wheel(tmp_path)
    install(wheel, tmp_path / "site", monkeypatch)
    nodes = engine_records(eg)
    with serving(FakeIndex(wheel)) as index:
        report = onboard(eg, index)
        again = onboard(eg, index)

    node_id = f"release:{DISTRIBUTION}:{VERSION}"
    assert report == again == {"state": "recorded", "release": node_id}
    stored = json.loads(nodes[node_id]["release_record"])
    evidence = wheel_release_evidence(wheel)
    assert stored["artifact_digests"] == sorted(
        [
            f"sha256:{hashlib.sha256(wheel.read_bytes()).hexdigest()}",
            f"sha256:{hashlib.sha256(SDIST).hexdigest()}",
            evidence.pin,
        ]
    )
    assert (stored["repo"], stored["version"]) == (DISTRIBUTION, VERSION)
    assert stored["published_at"] == 1795810553  # the index's upload time, in seconds
    _assert_the_record_names_its_indexed_commit(eg, stored)
    records = [c for c in eg.calls if c[0] == "RecordRelease"]
    assert [c[1] for c in records] == [GRAPH, GRAPH]  # the connector's own graph
    # The runner reads the pin the way it always does and accepts the installed wheel.
    pins = MedullaReleasePins(eg, GRAPH)
    session = _run_in_session(served_session(DISTRIBUTION))
    _run_in_session(verify_release(session, "alpha", pins))


@pytest.mark.real_release_gate
@pytest.mark.spec("ARBORA-HOST-R037.1")
def test_a_wheel_without_a_determinable_source_commit_is_never_recorded(
    eg: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    wheel = build_wheel(tmp_path, commit=None)
    install(wheel, tmp_path / "site", monkeypatch)
    nodes = engine_records(eg)
    with serving(FakeIndex(wheel)) as index:
        report, code = refused(eg, index)

    assert code == "RELEASE_PIN_MISSING"  # the gate stops the pass
    assert report == {"state": "not_recorded", "code": "RELEASE_SOURCE_UNKNOWN"}
    assert not nodes  # nothing was recorded, headless or otherwise
    assert not [c for c in eg.calls if c[0] in ("IndexRepository", "RecordRelease")]


@pytest.mark.real_release_gate
@pytest.mark.spec("ARBORA-HOST-R037.1")
def test_a_tampered_install_or_an_unrecorded_version_refuses(
    eg: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    wheel = build_wheel(tmp_path)
    site = tmp_path / "site"
    install(wheel, site, monkeypatch)
    nodes = engine_records(eg)
    pins = MedullaReleasePins(eg, GRAPH)

    async def verdict() -> str:
        try:
            await verify_release(await served_session(DISTRIBUTION), "alpha", pins)
        except ReleaseVerificationError as refusal:
            return str(refusal)
        return "accepted"

    assert _run_in_session(verdict()) == "RELEASE_PIN_MISSING"  # nothing recorded yet
    with serving(FakeIndex(wheel)) as index:
        onboard(eg, index)
    assert nodes and _run_in_session(verdict()) == "accepted"
    (site / "fakeconn/__init__.py").write_bytes(b"VALUE = 2\n")  # edited after install
    assert _run_in_session(verdict()) == "RELEASE_DIGEST_UNREPORTED"


@pytest.mark.real_release_gate
@pytest.mark.spec("ARBORA-HOST-R037.2")
def test_a_wheel_that_differs_from_the_index_digest_is_not_recorded(
    eg: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    wheel = build_wheel(tmp_path)
    install(wheel, tmp_path / "site", monkeypatch)
    nodes = engine_records(eg)
    with serving(FakeIndex(wheel, index_wheel_digest="0" * 64)) as index:
        report, code = refused(eg, index)

    assert code == "RELEASE_PIN_MISSING"  # the gate stops the pass
    assert report == {"state": "not_recorded", "code": "RELEASE_INDEX_DIGEST_MISMATCH"}
    assert not nodes and not [c for c in eg.calls if c[0] == "RecordRelease"]
    pins = MedullaReleasePins(eg, GRAPH)
    session = _run_in_session(served_session(DISTRIBUTION))
    with pytest.raises(ReleaseVerificationError, match="RELEASE_PIN_MISSING"):
        _run_in_session(verify_release(session, "alpha", pins))


@pytest.mark.real_release_gate
@pytest.mark.spec("ARBORA-HOST-R037.2")
def test_an_unreachable_index_or_a_taken_version_is_reported_not_raised(
    eg: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    wheel = build_wheel(tmp_path)
    install(wheel, tmp_path / "site", monkeypatch)
    nodes = engine_records(eg)
    nodes[f"release:{DISTRIBUTION}:{VERSION}"] = {
        "type": "Release",
        "release_record": '{"another": "record"}',
    }
    with serving(FakeIndex(wheel)) as index:
        taken, taken_code = refused(eg, index)
        down, down_code = refused(eg, SimpleNamespace(url="http://127.0.0.1:9/pypi"))

    # A record without digests is not a missing one (ARBORA-HOST-R037.4).
    assert taken_code == down_code == "RELEASE_PIN_UNAVAILABLE"
    assert taken == {"state": "not_recorded", "code": "RELEASE_VERSION_TAKEN"}
    assert down == {"state": "not_recorded", "code": "RELEASE_INDEX_UNAVAILABLE"}


def _metadata_with(*entries: str) -> str:
    return "Name: x\nVersion: 1\n" + "".join(f"Project-URL: {e}\n" for e in entries)


@pytest.mark.spec("ARBORA-HOST-R037.1")
def test_the_commit_is_read_from_the_source_commit_url_and_tag_from_the_release_url() -> (
    None
):
    from arbora.fleet.release_record import source_commit

    found = source_commit(
        _metadata_with(
            f"Source, {SOURCE_URL}",
            f"Commit, {SOURCE_URL}/commit/{SOURCE_COMMIT}",
            f"Tag, {SOURCE_URL}/releases/tag/v1.2.3",
        ),
        1,
    )
    assert (found.digest, found.repository, found.tag) == (
        SOURCE_COMMIT,
        SOURCE_URL,
        "v1.2.3",
    )


@pytest.mark.spec("ARBORA-HOST-R037.1")
@pytest.mark.parametrize(
    "entries",
    [
        (
            f"Commit, {SOURCE_COMMIT}",
            f"Source, {SOURCE_URL}",
        ),  # the bare digest the index refuses
        (f"Commit, {SOURCE_URL}/commit/{SOURCE_COMMIT}",),  # no Source
        (
            f"Commit, https://github.com/acme/other/commit/{SOURCE_COMMIT}",
            f"Source, {SOURCE_URL}",
        ),
        (f"Commit, {SOURCE_URL}/commit/{'A' * 40}", f"Source, {SOURCE_URL}"),
        (
            f"Commit, {SOURCE_URL}/commit/{SOURCE_COMMIT}",
            f"Source, {SOURCE_URL}",
            "Tag, v1.2.3",
        ),
        (
            f"Commit, {SOURCE_URL}/commit/{SOURCE_COMMIT}",
            f"Source, {SOURCE_URL}",
            f"Tag, {SOURCE_URL}/releases/tag/",
        ),
    ],
)
def test_a_commit_or_tag_that_is_not_a_url_of_the_source_is_refused(
    entries: tuple[str, ...],
) -> None:
    from arbora.fleet.release_record import ReleaseRecordRefused, source_commit

    with pytest.raises(ReleaseRecordRefused) as refused:
        source_commit(_metadata_with(*entries), 1)
    assert refused.value.code == "RELEASE_SOURCE_UNKNOWN"


@pytest.mark.spec("ARBORA-HOST-R037.5")
async def test_releases_asked_for_together_are_read_in_one_request() -> None:
    asked: list[list[str]] = []
    stored = msgpack.packb({"type": "Release"})

    class Client:
        async def _send(self, method: str, params: Any, graph: Any, **_: Any) -> Any:
            assert (method, graph) == ("GetNodePropertiesBatch", "g")
            asked.append(params["node_ids"])
            return [(n, stored if n == "r-7" else None) for n in params["node_ids"]]

    reads = ReleaseReads()
    names = [f"r-{number}" for number in range(40)]
    async with asyncio.timeout(10):
        found = await asyncio.gather(*(reads.read(Client(), "g", n) for n in names))
        assert asked == [sorted(names)]
        assert [n for n, body in zip(names, found, strict=True) if body] == ["r-7"]
        # A later question is a request of its own; nothing is remembered.
        assert await reads.read(Client(), "g", "r-8") is None
    assert asked[1:] == [["r-8"]]


@pytest.mark.spec("ARBORA-HOST-R037.5")
async def test_a_failed_read_of_releases_refuses_each_that_asked() -> None:
    class Client:
        async def _send(self, *_: Any, **__: Any) -> Any:
            raise ConnectionError("the engine is away")

    reads = ReleaseReads()
    answers = await asyncio.gather(
        *(reads.read(Client(), "g", n) for n in ("a", "b")), return_exceptions=True
    )
    assert [type(answer) for answer in answers] == [ConnectionError] * 2


class _Engine:
    """Decides a release as the engine does: it looks first and writes afterwards."""

    def __init__(self) -> None:
        self.held: dict[str, Any] = {}
        self.sent = 0

    async def send(self, request: dict[str, Any]) -> None:
        self.sent += 1
        name = f"{request['repo']}:{request['version']}"
        seen = self.held.get(name)
        await asyncio.sleep(0.01)
        if seen is None and name in self.held:
            raise ReleaseRecordRefused("RELEASE_SEALED")
        if self.held.setdefault(name, request) != request:
            raise ReleaseRecordRefused("RELEASE_VERSION_TAKEN")


async def _nothing(_source: Any) -> None:
    return None


def _all_at_once(parties: int) -> Any:
    """The last step before the write, which all reach before one goes on."""
    barrier = asyncio.Barrier(parties)

    async def reached(_source: Any) -> None:
        await barrier.wait()

    return reached


@pytest.mark.spec("ARBORA-HOST-R037.6")
async def test_connectors_of_one_release_share_its_one_record(tmp_path: Path) -> None:
    wheel, engine = build_wheel(tmp_path), _Engine()
    with serving(FakeIndex(wheel)) as index:
        recorder = ReleaseRecorder(PackageIndex(index.url))
        served = wheel_release_evidence(wheel)
        one = [recorder.record(served, engine.send, _nothing) for _ in range(35)]
        gives_up, *others = [asyncio.ensure_future(each) for each in one]
        await asyncio.sleep(0)
        gives_up.cancel()
        reports = await asyncio.gather(*others)
    release = f"release:{DISTRIBUTION}:{VERSION}"
    assert reports == [{"state": "recorded", "release": release}] * 34
    assert (engine.sent, len(index.hits), recorder.running) == (1, 2, {})


@pytest.mark.spec("ARBORA-HOST-R037.6")
async def test_a_refused_release_is_tried_again_by_the_next_that_asks(
    tmp_path: Path,
) -> None:
    wheel, engine = build_wheel(tmp_path), _Engine()
    served = wheel_release_evidence(wheel)
    with serving(FakeIndex(wheel)) as index:
        recorder = ReleaseRecorder(PackageIndex("http://127.0.0.1:9/pypi"))
        away = [recorder.record(served, engine.send, _nothing) for _ in range(3)]
        reports = await asyncio.gather(*away)
        refused_with = {report["code"] for report in reports}
        assert refused_with == {"RELEASE_INDEX_UNAVAILABLE"}
        recorder.index = PackageIndex(index.url)
        done = await recorder.record(served, engine.send, _nothing)
    assert done["state"] == "recorded"


@pytest.mark.spec("ARBORA-HOST-R037.6")
@pytest.mark.parametrize("same", [True, False], ids=["same", "another"])
async def test_two_arboras_that_write_one_release_at_once_end_well(
    tmp_path: Path, same: bool
) -> None:
    engine, reached = _Engine(), _all_at_once(2)
    first = build_wheel(tmp_path)
    (tmp_path / "other").mkdir()
    other = build_wheel(tmp_path / "other", b"VALUE = 2\n")
    with serving(FakeIndex(first)) as one, serving(FakeIndex(other)) as two:
        wheels = [(one, first), (one, first) if same else (two, other)]
        both = [
            ReleaseRecorder(PackageIndex(index.url)).record(
                wheel_release_evidence(wheel), engine.send, reached
            )
            for index, wheel in wheels
        ]
        reports = await asyncio.gather(*both)
    states = sorted(report.get("code", report["state"]) for report in reports)
    assert states == (
        ["recorded"] * 2 if same else ["RELEASE_VERSION_TAKEN", "recorded"]
    )
    assert engine.sent == 3  # the later one is asked again and compared
