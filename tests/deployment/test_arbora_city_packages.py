"""The packages of the base connectors are fetched once, at locked digests (ARBORA-DEPLOY-R019.15)."""

from __future__ import annotations

import hashlib
import io
import json
import threading
import zipfile
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from arbora.deployment.arbora_city_packages import (
    PackagesRefused,
    PackagesUnavailable,
    ensure_packages,
)


def _wheel(requires: str = "", member: str = "notes/__init__.py") -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr(member, "ANSWER = 42\n")
        archive.writestr(
            "notes-1.2.3.dist-info/METADATA",
            "Metadata-Version: 2.1\nName: notes\nVersion: 1.2.3\n"
            + (f"Requires-Dist: {requires}\n" if requires else ""),
        )
    return out.getvalue()


class _Index:
    """A package index on loopback; it counts what it is asked for."""

    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}
        self.reads: list[str] = []
        index = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                index.reads.append(self.path)
                body = index.files.get(self.path)
                self.send_response(200 if body is not None else 404)
                self.end_headers()
                self.wfile.write(body or b"")

            def log_message(self, *_: Any) -> None:
                return None

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.address = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def publish(self, wheel: bytes, url: str | None = None) -> None:
        digest = hashlib.sha256(wheel).hexdigest()
        self.files["/w.whl"] = wheel
        self.files["/pypi/notes/1.2.3/json"] = json.dumps(
            {
                "urls": [
                    {
                        "url": url or f"{self.address}/w.whl",
                        "digests": {"sha256": digest},
                    }
                ]
            }
        ).encode()


@pytest.fixture
def index() -> Iterator[_Index]:
    served = _Index()
    yield served
    served.server.shutdown()
    served.server.server_close()


def _lock(
    tmp_path: Path, wheel: bytes, filename: str = "notes-1.2.3-py3-none-any.whl"
) -> Path:
    path = tmp_path / "lock.json"
    entry = {
        "filename": filename,
        "sha256": hashlib.sha256(wheel).hexdigest(),
        "size": len(wheel),
    }
    package = {"name": "notes", "version": "1.2.3", "wheels": [entry]}
    path.write_text(json.dumps({"version": 1, "packages": [package]}))
    return path


@pytest.mark.spec("ARBORA-DEPLOY-R019.15")
def test_packages_are_fetched_once_and_a_wrong_digest_refuses(
    tmp_path: Path, index: _Index, capsys: pytest.CaptureFixture[str]
) -> None:
    wheel = _wheel("medulla")
    index.publish(wheel)
    lock, cache = _lock(tmp_path, wheel), tmp_path / "cache"
    folder = ensure_packages(f"{index.address}/pypi", lock=lock, cache=cache)
    assert (folder / "notes" / "__init__.py").read_text() == "ANSWER = 42\n"
    printed = capsys.readouterr()
    assert printed.out == "" and "notes 1.2.3" in printed.err and "MB" in printed.err

    reads = len(index.reads)
    assert ensure_packages(f"{index.address}/pypi", lock=lock, cache=cache) == folder
    assert len(index.reads) == reads and capsys.readouterr().err == ""

    # The index now serves other bytes under the locked digest.
    index.files["/w.whl"] = wheel[:-1] + b"x"
    other = tmp_path / "other"
    with pytest.raises(PackagesRefused, match="another digest"):
        ensure_packages(f"{index.address}/pypi", lock=lock, cache=other)
    assert not [p for p in other.iterdir() if p.is_dir()]


@pytest.mark.spec("ARBORA-DEPLOY-R019.15")
def test_no_answer_is_unavailable_and_leaves_no_folder(
    tmp_path: Path, index: _Index
) -> None:
    lock, cache = _lock(tmp_path, _wheel()), tmp_path / "cache"
    index.server.shutdown()
    index.server.server_close()
    with pytest.raises(PackagesUnavailable, match=r"notes 1\.2\.3") as missing:
        ensure_packages(f"{index.address}/pypi", lock=lock, cache=cache)
    assert not isinstance(missing.value, PackagesRefused)
    assert missing.value.code == "ARBORA_CITY_PACKAGES_UNAVAILABLE"
    assert not [p for p in cache.iterdir() if p.is_dir()]


@pytest.mark.spec("ARBORA-DEPLOY-R019.15")
@pytest.mark.parametrize(
    ("wheel", "filename", "url", "message"),
    [
        (_wheel("medulla<1"), None, None, "notes needs medulla<1, found"),
        (_wheel("not-installed-anywhere"), None, None, "found None"),
        (_wheel(member="../outside.py"), None, None, "outside its folder"),
        (
            _wheel(),
            "notes-1.2.3-cp27-cp27m-win32.whl",
            None,
            "no wheel for this Python",
        ),
        (_wheel(), None, "http://packages.example/w.whl", "locked digest"),
    ],
    ids=["conflict", "missing-requirement", "path", "platform", "foreign-address"],
)
def test_a_package_that_does_not_fit_refuses(
    tmp_path: Path,
    index: _Index,
    wheel: bytes,
    filename: str | None,
    url: str | None,
    message: str,
) -> None:
    index.publish(wheel, url)
    lock = _lock(tmp_path, wheel, filename or "notes-1.2.3-py3-none-any.whl")
    with pytest.raises(PackagesRefused, match=message):
        ensure_packages(f"{index.address}/pypi", lock=lock, cache=tmp_path / "cache")
    assert not (tmp_path / "outside.py").exists()
