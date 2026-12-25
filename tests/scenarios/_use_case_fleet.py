"""The released connectors of the use cases before the invented systems."""

from __future__ import annotations

import asyncio
import base64
import gzip
import hashlib
import json
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path
from typing import Any

from tests import test_real_boot as real_boot
from tests.test_real_boot_fleet_speed import _create_tenant_graph

__all__ = ["SERVED_AS", "CapturedFleet", "pack_index", "server_of"]

_HERE = Path(__file__).resolve().parent
_PER_PROCESS = 5
#: Connectors of the catalogue whose server has another name than their package.
SERVED_AS = {
    "ciso-assistant-api": "ciso-assistant-mcp",
    "emerald-exchange": "emerald-exchange-mcp",
    "erpnext-agent": "erpnext-mcp",
    "github-agent": "github-mcp",
    "keycloak-agent": "keycloak-mcp",
    "langfuse-agent": "langfuse",
    "listmonk-api": "listmonk-mcp",
    "nextcloud-agent": "nextcloud-mcp",
    "plane-agent": "plane-mcp",
    "servicenow-api": "servicenow-mcp",
    "systems-manager": "systems-manager-mcp",
    "uptime-kuma-agent": "uptime-kuma",
    "webarchiver": "webarchiver-mcp",
}


def server_of(connector: str) -> str:
    return SERVED_AS.get(connector, connector)


def pack_index(path: Path) -> dict[tuple[str, str], Any]:
    """Every entry of a pack by kind and name, with its body as JSON where it is JSON."""
    index, _, held = gzip.decompress(path.read_bytes()).partition(b"\n")
    found = {}
    for entry in json.loads(index)["pack"]["archive"]["entries"]:
        place = entry["body"]
        body = held[place["offset"] : place["offset"] + place["length"]]
        if entry["kind"] in ("tool", "prompt"):
            found[entry["kind"], entry["name"]] = {**entry, "body": json.loads(body)}
    return found


def _wheel(directory: Path, name: str, pack: Path) -> Path:
    """The wheel of one captured connector: the server, its pack and the release record."""
    module = f"{name}_captured".replace("-", "_")
    info, source = f"{module}-1.0.0.dist-info", "https://github.com/acme/captured"
    commit = hashlib.sha256(name.encode()).hexdigest()
    lines = [
        "Metadata-Version: 2.1",
        f"Name: {name}-captured",
        "Version: 1.0.0",
        f"Project-URL: Source, {source}",
        f"Project-URL: Commit, {source}/commit/{commit}",
        "",
    ]
    entry = f"[scion_sdk.connector]\n{name} = {module}:connector\n"
    files = {
        f"{module}.py": (_HERE / "_captured_connector.py").read_bytes(),
        f"{module}_pack/connector_pack.gz": pack.read_bytes(),
        f"{info}/METADATA": "\n".join(lines).encode(),
        f"{info}/WHEEL": b"Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
        f"{info}/entry_points.txt": entry.encode(),
    }

    def row(path: str, data: bytes) -> str:
        digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest())
        return f"{path},sha256={digest.rstrip(b'=').decode()},{len(data)}"

    rows = [row(path, data) for path, data in files.items()]
    files[f"{info}/RECORD"] = "\n".join([*rows, f"{info}/RECORD,,", ""]).encode()
    wheel = directory / f"{name}-captured-1.0.0-py3-none-any.whl"
    with zipfile.ZipFile(wheel, "w") as archive:
        for path, data in files.items():
            archive.writestr(path, data)
    return wheel


class CapturedFleet:
    """The connectors, already running when arbora starts, as in a deployment."""

    def __init__(self, names: list[str], packs: Path, room: Path) -> None:
        self.names, self._packs, self.room = names, packs, room
        self._running: list[subprocess.Popen[Any]] = []

    def before_serve(self, setup: dict[str, Any]) -> None:
        root = setup["root"] / "captured"
        site, wheels = root / "site", root / "wheels"
        site.mkdir(parents=True)
        wheels.mkdir()
        made = {
            f"{name}-captured": _wheel(wheels, name, self._packs / f"{name}.gz")
            for name in self.names
        }
        real_boot._install_fixture_wheels(made, site)
        shutil.copy(_HERE / "_use_case_systems.py", site / "use_case_systems.py")
        asyncio.run(_create_tenant_graph(setup))
        real_boot._record_from_index(Path(setup["socket_path"]), setup["secret"], made)
        self._serve(setup["config_dir"] / "mcp_config.json", site)

    def _serve(self, config: Path, site: Path) -> None:
        ports = real_boot._free_ports(len(self.names))
        places = [f"{p}:{n}" for p, n in zip(ports, self.names, strict=True)]
        environment = {
            **os.environ,
            "PYTHONPATH": str(site),
            "USE_CASE_PACKS": str(self._packs.resolve()),
            "USE_CASE_ROOM": str(self.room),
        }
        for first in range(0, len(places), _PER_PROCESS):
            module = f"{self.names[first]}_captured".replace("-", "_")
            served = places[first : first + _PER_PROCESS]
            command = [sys.executable, "-m", module, *served]
            self._running.append(subprocess.Popen(command, env=environment))
        for port, name in zip(ports, self.names, strict=True):
            real_boot._wait(
                lambda p=port: real_boot._listening(p), timeout=240, what=name
            )
        servers = {
            name: {
                "url": f"http://127.0.0.1:{port}/mcp",
                "transport": "streamable-http",
            }
            for port, name in zip(ports, self.names, strict=True)
        }
        config.write_text(json.dumps({"mcpServers": servers}))

    def calls(self) -> list[dict[str, Any]]:
        """Every call that reached a system, in its order."""
        path = self.room / "calls.jsonl"
        rows = path.read_text().splitlines() if path.exists() else []
        return [json.loads(row) for row in rows]

    def stop(self) -> None:
        for process in self._running:
            real_boot._kill(process)
