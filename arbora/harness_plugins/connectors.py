"""Connectors on the local door: stdio children of the one fleet file.

``ARBORA-HARNESS-PLUGINS-R016.4``: ``arbora plugin connector add|remove|list``
edits the fleet file of :func:`arbora.core.settings.mcp_config_path` and nothing
else. The harness configuration gains no entry: every connector is reached
through the one door with ``find`` and ``fleet.call``. The child command comes
from the registry's connector package for that name; the release integrity gate
of ``ARBORA-HOST-R037.3`` verifies each child at its first launch.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from arbora.fleet.coverage import (
    FleetCoverageError,
    RegisteredConnector,
    registered_connectors,
)
from arbora.fleet.mcp_catalog import parse_mcp_servers

#: Launches one connector package from the package index, as its own process.
LAUNCHER = "uvx"
SERVERS_KEYS = ("mcpServers", "servers")


class ConnectorUnknown(LookupError):
    """The registry names no connector ``name``; nothing is written."""

    code = "CONNECTOR_UNKNOWN"


@dataclass(frozen=True)
class ConnectorRow:
    name: str
    package: str
    digest: str


def child_entry(connector: RegisteredConnector) -> dict[str, Any]:
    """The stdio child of one registered connector: its package, launched by name."""
    return {"command": LAUNCHER, "args": [connector.repo]}


def entry_digest(entry: Mapping[str, Any]) -> str:
    """SHA-256 of the canonical child entry, so a changed command shows in ``list``."""
    text = json.dumps(dict(entry), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()


def registry(path: Path | None = None) -> tuple[RegisteredConnector, ...]:
    """The org registry, or none when this machine holds no registry file."""
    try:
        return registered_connectors(path)
    except FleetCoverageError:
        return ()


def _read(path: Path) -> tuple[dict[str, Any], str]:
    """The fleet file as a mapping and the key holding its servers."""
    if not path.is_file():
        return {}, SERVERS_KEYS[0]
    raw = path.read_bytes()
    document = json.loads(raw.decode("utf-8"))
    parse_mcp_servers(raw)
    key = next((k for k in SERVERS_KEYS if k in document), SERVERS_KEYS[0])
    return document, key


def _write(path: Path, document: Mapping[str, Any]) -> None:
    """Replace the fleet file in one rename, mode 0600, so a reader never sees half."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, name = tempfile.mkstemp(dir=path.parent, prefix=".mcp_config-")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as out:
            json.dump(document, out, indent=2, sort_keys=True)
            out.write("\n")
        os.chmod(name, 0o600)
        os.replace(name, path)
    except BaseException:
        Path(name).unlink(missing_ok=True)
        raise


def add(path: Path, name: str, known: Sequence[RegisteredConnector]) -> ConnectorRow:
    """Add the stdio child of ``name``; an unknown name writes nothing."""
    connector = next((c for c in known if name in (c.server, c.repo)), None)
    if connector is None:
        raise ConnectorUnknown(name)
    document, key = _read(path)
    servers = dict(document.get(key) or {})
    entry = child_entry(connector)
    servers[connector.server] = entry
    _write(path, {**document, key: servers})
    return ConnectorRow(connector.server, connector.repo, entry_digest(entry))


def remove(path: Path, name: str) -> bool:
    """Delete the child ``name``; ``False`` when the file held no such child."""
    document, key = _read(path)
    servers = dict(document.get(key) or {})
    if name not in servers:
        return False
    del servers[name]
    _write(path, {**document, key: servers})
    return True


def rows(path: Path) -> list[ConnectorRow]:
    """Every stdio child of the fleet file with its package and entry digest."""
    document, key = _read(path)
    found = []
    for name, entry in sorted((document.get(key) or {}).items()):
        if not isinstance(entry, dict) or "command" not in entry:
            continue
        args = entry.get("args") or [""]
        found.append(ConnectorRow(name, str(args[0]), entry_digest(entry)))
    return found


__all__ = [
    "ConnectorRow",
    "ConnectorUnknown",
    "add",
    "child_entry",
    "entry_digest",
    "registry",
    "remove",
    "rows",
]
