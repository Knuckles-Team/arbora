"""The root variant of the workspace file operations (ARBORA-OPS-R910).

``workspace.files.*`` is registered in :mod:`arbora.api.ops.workspace` (ARBORA-OPS-R946.1).
A call without ``workspace_id`` runs here against the setting ``workspace.root`` (environment
``ARBORA_WORKSPACE_ROOT``); a call with one goes to the workspace host. :func:`resolve_under_root`
is arbora's only path function: a path is resolved with symlinks and must stay under the
root, else ``PATH_ESCAPE``. A write is atomic (a temporary file and a rename). Its
``if_match`` is the SHA-256 hex of the content last read, or ``none`` for a new file; a stale
one refuses ``FILE_CONFLICT``. A write of the same digest returns without rewriting.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import mimetypes
import os
import tempfile
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from types import MappingProxyType
from typing import Any

from arbora.api.invoke.pipeline import OperationRefused
from arbora.core.environment import read_env

MAX_FILE_BYTES = 16 * 1024 * 1024
MAX_LIST_ENTRIES = 1000
NEW_FILE = "none"
SETTING = "workspace.root"


def configured_root() -> Path:
    """The workspace root, or ``CONFIGURATION_MISSING`` naming the setting."""

    raw = str(read_env("ARBORA_WORKSPACE_ROOT") or "").strip()
    if not raw:
        raise OperationRefused("CONFIGURATION_MISSING", {"setting": SETTING})
    return Path(raw).resolve()


def resolve_under_root(root: Path, path: str) -> Path:
    """``path`` under ``root`` with symlinks resolved, else ``PATH_ESCAPE``."""
    if "\x00" in path or Path(path).is_absolute():
        raise OperationRefused("PATH_ESCAPE")
    target = (root / path).resolve()
    if target != root and root not in target.parents:
        raise OperationRefused("PATH_ESCAPE")
    return target


def _modified(stat: os.stat_result) -> str:
    moment = datetime.fromtimestamp(stat.st_mtime, tz=UTC)
    return moment.isoformat(timespec="microseconds").replace("+00:00", "Z")


def _rev(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _entry(root: Path, target: Path) -> dict[str, Any]:
    stat = target.stat()
    return {
        "schema_version": 1,
        "path": str(target.relative_to(root)) or ".",
        "kind": "directory" if target.is_dir() else "file",
        "size": 0 if target.is_dir() else stat.st_size,
        "rev": None if target.is_dir() else _rev(target.read_bytes()),
        "modified_at": _modified(stat),
    }


def root_files_list(params: Mapping[str, Any]) -> dict[str, Any]:
    root = configured_root()
    target = resolve_under_root(root, params.get("path") or "")
    if not target.is_dir():
        raise OperationRefused("FILE_NOT_FOUND")
    entries: list[dict[str, Any]] = []
    for child in sorted(target.iterdir(), key=lambda item: item.name):
        if len(entries) >= MAX_LIST_ENTRIES:
            break
        try:
            resolve_under_root(root, str(child.relative_to(root)))
            entries.append(_entry(root, child))
        except (OperationRefused, OSError):
            continue
    return {"schema_version": 1, "entries": entries, "next_cursor": None}


def root_files_read(params: Mapping[str, Any]) -> dict[str, Any]:
    root = configured_root()
    target = resolve_under_root(root, params["path"])
    if not target.is_file():
        raise OperationRefused("FILE_NOT_FOUND")
    if target.stat().st_size > MAX_FILE_BYTES:
        raise OperationRefused("FILE_TOO_LARGE", {"limit": MAX_FILE_BYTES})
    data = target.read_bytes()
    return {
        "schema_version": 1,
        "path": params["path"],
        "rev": _rev(data),
        "size": len(data),
        "media_type": mimetypes.guess_type(target.name)[0]
        or "application/octet-stream",
        "content_base64": base64.b64encode(data).decode(),
    }


def root_files_write(params: Mapping[str, Any]) -> dict[str, Any]:
    root = configured_root()
    target = resolve_under_root(root, params["path"])
    try:
        data = base64.b64decode(params["content_base64"], validate=True)
    except (binascii.Error, ValueError) as exc:
        raise OperationRefused("INVALID_ARGUMENT", {"field": "content_base64"}) from exc
    if len(data) > MAX_FILE_BYTES:
        raise OperationRefused("FILE_TOO_LARGE", {"limit": MAX_FILE_BYTES})
    if target == root or target.is_dir():
        raise OperationRefused("INVALID_ARGUMENT", {"field": "path"})
    expected = params["if_match"]
    result = {
        "schema_version": 1,
        "path": params["path"],
        "rev": _rev(data),
        "size": len(data),
    }
    if target.exists():
        current = _rev(target.read_bytes())
        if expected != current:
            raise OperationRefused("FILE_CONFLICT")
        if current == result["rev"]:
            return result
    elif expected != NEW_FILE:
        raise OperationRefused("FILE_CONFLICT")
    target.parent.mkdir(parents=True, exist_ok=True)
    resolve_under_root(root, str(target.parent.relative_to(root)))
    handle, temporary = tempfile.mkstemp(dir=target.parent)
    try:
        with os.fdopen(handle, "wb") as out:
            out.write(data)
        os.replace(temporary, target)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    return result


def root_files_delete(params: Mapping[str, Any]) -> dict[str, Any]:
    root = configured_root()
    target = resolve_under_root(root, params["path"])
    if target == root or not target.is_file():
        raise OperationRefused("FILE_NOT_FOUND")
    target.unlink()
    return {"schema_version": 1, "removed": [params["path"]]}


ROOT_VARIANTS = MappingProxyType(
    {
        "workspace.files.list": root_files_list,
        "workspace.files.read": root_files_read,
        "workspace.files.write": root_files_write,
        "workspace.files.delete": root_files_delete,
    }
)
