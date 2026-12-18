"""Workspace file operations, root variant, with path-escape refusal (ARBORA-OPS-R910)."""

from __future__ import annotations

import base64
import hashlib
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import workspace_files as wf

pytestmark = pytest.mark.spec("ARBORA-OPS-R910")


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    monkeypatch.setenv("ARBORA_WORKSPACE_ROOT", str(workspace))
    return workspace


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _code(call: Callable[[], Any]) -> str:
    with pytest.raises(OperationRefused) as refused:
        call()
    return refused.value.code


def _write(path: str, data: bytes, if_match: str = "none") -> dict[str, Any]:
    return wf.root_files_write(
        {"path": path, "content_base64": _b64(data), "if_match": if_match}
    )


def test_dotdot_and_symlink_escape_are_refused(root: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside.txt"
    outside.write_text("secret")
    (root / "link").symlink_to(outside)
    (root / "dirlink").symlink_to(tmp_path)
    for path in ("../outside.txt", "link", "dirlink/outside.txt", "/etc/passwd"):
        assert _code(lambda p=path: wf.root_files_read({"path": p})) == "PATH_ESCAPE"
        assert _code(lambda p=path: _write(p, b"x")) == "PATH_ESCAPE"
    assert outside.read_text() == "secret"
    assert wf.root_files_list({})["entries"] == []


def test_write_read_list_delete_round_trip(root: Path) -> None:
    written = _write("a/b.txt", b"hello")
    assert written == {
        "schema_version": 1,
        "path": "a/b.txt",
        "rev": _sha(b"hello"),
        "size": 5,
    }
    read = wf.root_files_read({"path": "a/b.txt"})
    assert base64.b64decode(read["content_base64"]) == b"hello" and read["rev"] == _sha(
        b"hello"
    )
    assert read["media_type"] == "text/plain"
    listed = wf.root_files_list({"path": "a"})
    assert [(e["path"], e["kind"], e["size"]) for e in listed["entries"]] == [
        ("a/b.txt", "file", 5)
    ]
    assert wf.root_files_delete({"path": "a/b.txt"})["removed"] == ["a/b.txt"]
    assert _code(lambda: wf.root_files_read({"path": "a/b.txt"})) == "FILE_NOT_FOUND"


def test_write_conflict_on_stale_if_match(root: Path) -> None:
    _write("f", b"1")
    assert (
        _code(lambda: _write("f", b"2")) == "FILE_CONFLICT"
    )  # "none" on an existing file
    assert _code(lambda: _write("f", b"2", "0" * 64)) == "FILE_CONFLICT"
    assert _write("f", b"2", _sha(b"1"))["rev"] == _sha(b"2")
    assert (
        _code(lambda: _write("new", b"3", _sha(b"1"))) == "FILE_CONFLICT"
    )  # a rev for a new file
    assert (root / "f").read_bytes() == b"2" and not (root / "new").exists()


def test_a_write_of_the_same_digest_returns_without_rewriting(root: Path) -> None:
    _write("f", b"same")
    before = (root / "f").stat().st_mtime_ns
    assert _write("f", b"same", _sha(b"same"))["rev"] == _sha(b"same")
    assert (root / "f").stat().st_mtime_ns == before


def test_size_limit_is_refused(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(wf, "MAX_FILE_BYTES", 4)
    assert _code(lambda: _write("f", b"12345")) == "FILE_TOO_LARGE"
    (root / "g").write_bytes(b"12345")
    assert _code(lambda: wf.root_files_read({"path": "g"})) == "FILE_TOO_LARGE"
    assert not (root / "f").exists()


def test_an_unconfigured_root_refuses_configuration_missing_naming_the_setting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("ARBORA_WORKSPACE_ROOT", raising=False)
    with pytest.raises(OperationRefused) as refused:
        wf.root_files_list({})
    assert refused.value.code == "CONFIGURATION_MISSING"
    assert refused.value.details == {"setting": "workspace.root"}


async def test_the_served_files_operation_runs_the_root_variant_without_a_workspace_id(
    root: Path,
) -> None:
    from tests.api._workspace_support import FakeHost, caller, context, run

    host = FakeHost()
    ctx = context(host, caller("workspace:write"))
    out = await run(
        ctx,
        "workspace.files.write",
        {"path": "x.txt", "content_base64": _b64(b"x"), "if_match": "none"},
    )
    assert out["value"]["rev"] == _sha(b"x") and host.calls == []
