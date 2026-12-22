"""Workspace file operations with path-escape refusal (ARBORA-OPS-R910)."""

from __future__ import annotations

import base64
from pathlib import Path
from typing import Any

import pytest

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import workspace_files as wf
from tests.api._knowledge_support import NO_OP

pytestmark = pytest.mark.spec("ARBORA-OPS-R910")


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    monkeypatch.setenv("ARBORA_WORKSPACE_ROOT", str(workspace))
    monkeypatch.setattr(wf, "configured_root", lambda: workspace.resolve())
    return workspace


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


async def _code(awaitable: Any) -> str:
    with pytest.raises(OperationRefused) as refused:
        await awaitable
    return refused.value.code


async def test_dotdot_and_symlink_escape_are_refused(
    root: Path, tmp_path: Path
) -> None:
    outside = tmp_path / "outside.txt"
    outside.write_text("secret")
    (root / "link").symlink_to(outside)
    (root / "dirlink").symlink_to(tmp_path)
    for path in ("../outside.txt", "link", "dirlink/outside.txt", "/etc/passwd"):
        assert (
            await _code(wf.handle_files_read(None, {"path": path}, NO_OP))
            == "PATH_ESCAPE"
        )
        write = wf.handle_files_write(
            None, {"path": path, "content_base64": _b64(b"x")}, NO_OP
        )
        assert await _code(write) == "PATH_ESCAPE"
    assert outside.read_text() == "secret"
    listed = await wf.handle_files_list(None, {}, NO_OP)
    assert [e["name"] for e in listed["value"]["entries"]] == []


async def test_write_read_list_delete_round_trip(root: Path) -> None:
    written = await wf.handle_files_write(
        None, {"path": "a/b.txt", "content_base64": _b64(b"hello")}, NO_OP
    )
    assert written["value"] == {"path": "a/b.txt", "size": 5}
    read = await wf.handle_files_read(None, {"path": "a/b.txt"}, NO_OP)
    assert base64.b64decode(read["value"]["content_base64"]) == b"hello"
    assert read["value"]["media_type"] == "text/plain"
    listed = await wf.handle_files_list(None, {"path": "a"}, NO_OP)
    assert [(e["name"], e["kind"], e["size"]) for e in listed["value"]["entries"]] == [
        ("b.txt", "file", 5)
    ]
    assert (await wf.handle_files_delete(None, {"path": "a/b.txt"}, NO_OP))[
        "value"
    ] == {"deleted": True}
    assert (
        await _code(wf.handle_files_read(None, {"path": "a/b.txt"}, NO_OP))
        == "NOT_FOUND"
    )


async def test_write_conflict_on_stale_modified_at(root: Path) -> None:
    await wf.handle_files_write(
        None, {"path": "f", "content_base64": _b64(b"1")}, NO_OP
    )
    stamp = wf._modified((root / "f").stat())
    ok = await wf.handle_files_write(
        None,
        {"path": "f", "content_base64": _b64(b"2"), "expected_modified_at": stamp},
        NO_OP,
    )
    assert ok["value"]["size"] == 1
    stale = wf.handle_files_write(
        None,
        {
            "path": "f",
            "content_base64": _b64(b"3"),
            "expected_modified_at": "2000-01-01T00:00:00.000000Z",
        },
        NO_OP,
    )
    assert await _code(stale) == "WRITE_CONFLICT"
    assert (root / "f").read_bytes() == b"2"


async def test_size_limit_is_refused(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(wf, "MAX_FILE_BYTES", 4)
    big = wf.handle_files_write(
        None, {"path": "f", "content_base64": _b64(b"12345")}, NO_OP
    )
    assert await _code(big) == "PAYLOAD_TOO_LARGE"
    (root / "g").write_bytes(b"12345")
    assert (
        await _code(wf.handle_files_read(None, {"path": "g"}, NO_OP))
        == "PAYLOAD_TOO_LARGE"
    )
    assert not (root / "f").exists()


async def test_an_unconfigured_root_is_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("ARBORA_WORKSPACE_ROOT", raising=False)
    assert await _code(wf.handle_files_list(None, {}, NO_OP)) == "UNAVAILABLE"


@pytest.mark.spec("ARBORA-IDENTITY-R004.1")
@pytest.mark.parametrize(
    "path",
    ["data/arbora/access", "data/arbora/access/secret-8000", "link/secret-8000"],
)
def test_no_file_operation_reaches_the_local_secret(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, path: str
) -> None:
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    access = tmp_path / "data" / "arbora" / "access"
    access.mkdir(parents=True)
    (access / "secret-8000").write_text("s")
    (tmp_path / "link").symlink_to(access)
    root = tmp_path.resolve()

    for reach in (wf.resolve_under_root, wf._writable):
        with pytest.raises(OperationRefused, match="PATH_ESCAPE"):
            reach(root, path)
    assert wf.resolve_under_root(root, "data") == root / "data"


@pytest.mark.spec("ARBORA-IDENTITY-R004.1")
@pytest.mark.parametrize(
    "path",
    [
        "data/arbora",
        "data/arbora/identity/keys",
        "data/arbora/engine/graph",
        "data/arbora/notes.txt",
        "store/graph",
        "backups/one",
    ],
)
def test_no_file_operation_reaches_the_data_store_or_backups(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, path: str
) -> None:
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("GRAPH_SERVICE_PERSIST_DIR", str(tmp_path / "store"))
    monkeypatch.setenv("MEDULLA_BACKUP_ROOT", str(tmp_path / "backups"))
    with pytest.raises(OperationRefused, match="PATH_ESCAPE"):
        wf.resolve_under_root(tmp_path.resolve(), path)


@pytest.mark.spec("ARBORA-IDENTITY-R004.1")
def test_a_workspace_inside_the_data_folder_is_served_without_its_secrets(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    data = (tmp_path / "arbora").resolve()
    workspace = data / "workspace"
    assert wf.resolve_under_root(workspace, "a.txt") == workspace / "a.txt"
    for sealed in ("access", "identity", "engine"):
        with pytest.raises(OperationRefused, match="PATH_ESCAPE"):
            wf.resolve_under_root(data, sealed)
