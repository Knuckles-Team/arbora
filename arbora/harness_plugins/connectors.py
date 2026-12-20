"""Connectors on the local door (ARBORA-HARNESS-PLUGINS-R016.4, R016.5).

A bundle with no remote door runs the arbora console script over stdio. A
connector joins that door as one stdio child in the fleet file of
:func:`arbora.core.settings.mcp_config_path`: the harness configuration gains no
entry, because every connector is reached through the one door with ``find`` and
``fleet.call``. The registry is the set of installed connector packages. A child
launches through the release integrity gate of ``ARBORA-HOST-R037.3`` at its
first call, so this module never starts one.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from importlib import metadata
from pathlib import Path
from typing import Any

from scion_sdk.connector import (
    Connector,
    ResolvedConnector,
    installed_connectors,
)

from arbora.fleet.mcp_catalog import parse_mcp_servers

__all__ = [
    "ConnectorEntry",
    "ConnectorRefused",
    "add_child",
    "list_children",
    "registered_connectors",
    "remove_child",
]

LAUNCHER = "uvx"


class ConnectorRefused(ValueError):
    """The connector command refused; nothing was written."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code


@dataclass(frozen=True)
class ConnectorEntry:
    """One registered connector: its fleet name, package, version and setting names."""

    name: str
    package: str
    version: str
    settings: tuple[str, ...] = ()

    def child(self) -> dict[str, Any]:
        """The stdio child entry of the fleet file; it holds no setting value."""
        return {
            "command": LAUNCHER,
            "args": [f"{self.package}@{self.version}", "--transport", "stdio"],
        }


def _serves_tools(resolved: ResolvedConnector) -> bool:
    """Whether the package runs a server; a content-only package has none to add."""
    return (
        resolved.connector != Connector()
        or importlib.util.find_spec(f"{resolved.package}.tools") is not None
    )


def registered_connectors() -> tuple[ConnectorEntry, ...]:
    """The installed connector packages that serve tools, by name.

    Setting names are the literal reads. A content-only package (skills, prompts
    or ontology) has no server to launch, so it is not a connector to add.
    """
    from scion_sdk.env_scan import scan_setting_calls

    entries = [
        ConnectorEntry(
            name=resolved.name,
            package=resolved.distribution,
            version=resolved.version,
            settings=tuple(sorted(scan_setting_calls(resolved.dirs.root))),
        )
        for resolved in filter(_serves_tools, installed_connectors())
    ]
    return tuple(sorted(entries, key=lambda entry: entry.name))


def _read(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    document = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(document, dict):
        raise ConnectorRefused("FLEET_FILE_MALFORMED", path.name)
    return document


def _servers(document: Mapping[str, Any]) -> dict[str, Any]:
    if not document:
        return {}
    return dict(parse_mcp_servers(json.dumps(document).encode()))


def _write(path: Path, document: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temp = tempfile.mkstemp(dir=path.parent, prefix=".fleet-", suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            json.dump(document, stream, indent=2, sort_keys=True)
            stream.write("\n")
        os.replace(temp, path)
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise


def _with_servers(
    document: Mapping[str, Any], servers: Mapping[str, Any]
) -> dict[str, Any]:
    kept = {k: v for k, v in document.items() if k not in ("mcpServers", "servers")}
    return {**kept, "mcpServers": dict(sorted(servers.items()))}


def add_child(name: str, path: Path, registry: Sequence[ConnectorEntry]) -> str:
    """Add the stdio child of ``name``; an unknown name refuses and writes nothing."""
    entry = next((e for e in registry if e.name == name), None)
    if entry is None:
        raise ConnectorRefused("CONNECTOR_UNKNOWN", name)
    document = _read(path)
    servers = _servers(document)
    servers[name] = entry.child()
    _write(path, _with_servers(document, servers))
    return name


def remove_child(name: str, path: Path) -> bool:
    """Delete the child ``name``; ``False`` when it was not there (nothing written)."""
    document = _read(path)
    servers = _servers(document)
    if name not in servers:
        return False
    del servers[name]
    _write(path, _with_servers(document, servers))
    return True


def _digest(package: str) -> str:
    """The installed content digest of ``package``: SHA-256 of its RECORD, or empty."""
    try:
        record = metadata.distribution(package).read_text("RECORD")
    except metadata.PackageNotFoundError:
        return ""
    return "sha256:" + hashlib.sha256(record.encode()).hexdigest() if record else ""


def list_children(path: Path) -> list[dict[str, str]]:
    """Each child of the fleet file with its package and installed digest."""
    rows = []
    for name, spec in sorted(_servers(_read(path)).items()):
        args = spec.get("args") if isinstance(spec, dict) else None
        launch = str(args[0]) if isinstance(args, list) and args else ""
        package = launch.split("@", 1)[0]
        rows.append({"name": str(name), "package": package, "digest": _digest(package)})
    return rows
