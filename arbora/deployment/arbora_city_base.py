"""The base connectors of arbora-city: real, and bounded to the folder of the run.

ARBORA-DEPLOY-R019.14: a base connector is a released package in its own loopback process.
Its settings and its allow-list of tools come from the profile entry, and the connector
enforces them itself. It gets a home of its own and no credential of the person.
ARBORA-DEPLOY-R019.16: what it made outside its folder carries the label of the run, and the
cleanup command of the connector removes it.
"""

from __future__ import annotations

import os
import shutil
import subprocess  # nosec B404 - fixed argv, no shell
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from arbora.core.own_python import python_command
from arbora.deployment.arbora_city_fleet import BaseEntry

LOOPBACK = "127.0.0.1"
#: Below the state directory: one private folder for each base connector of the run.
BASE_DIR = Path("base")

#: Runs one command to its end under an environment and returns its status.
Runner = Callable[[Sequence[str], Mapping[str, str]], int]

_CALL = (
    "import importlib, sys; module, name = sys.argv.pop(1).split(':'); "
    "sys.exit(getattr(importlib.import_module(module), name)())"
)


@dataclass(frozen=True, slots=True)
class BaseRun:
    """What one run gives its base connectors: a folder, a label and the packages."""

    folder: Path
    label: str
    packages: Path

    def files(self, entry: BaseEntry) -> Path:
        return self.folder / entry.server / "files"

    def home(self, entry: BaseEntry) -> Path:
        return self.folder / entry.server / "home"


def base_environment(entry: BaseEntry, run: BaseRun) -> dict[str, str]:
    """The settings of one base connector; the launcher adds only its allow-list to them."""
    values = {
        "{folder}": str(run.files(entry)),
        "{home}": str(run.home(entry)),
        "{label}": run.label,
    }
    settings = {}
    for name, value in entry.settings.items():
        for placeholder, given in values.items():
            value = value.replace(placeholder, given)
        settings[name] = value
    return {
        **settings,
        "HOME": str(run.home(entry)),
        "XDG_DATA_HOME": str(run.home(entry) / ".local" / "share"),
        "PYTHONPATH": str(run.packages),
        "MCP_ENABLED_TOOLS": ",".join(entry.tools),
    }


def base_command(entry: BaseEntry) -> list[str]:
    """One base connector on its own loopback port, by its own start function."""
    return python_command(
        "-c",
        _CALL,
        entry.start,
        "--transport",
        "streamable-http",
        "--host",
        LOOPBACK,
        "--port",
        str(entry.port),
        "--auth-type",
        "none",
    )


def cleanups(entries: Iterable[BaseEntry], run: BaseRun) -> list[dict[str, Any]]:
    """The cleanup commands of the run, as its record keeps them before anything starts."""
    return [
        {
            "server": entry.server,
            "label": run.label,
            "command": python_command("-c", _CALL, entry.cleanup),
            "environment": base_environment(entry, run),
        }
        for entry in entries
        if entry.cleanup
    ]


def failed_cleanups(record: Mapping[str, Any], runner: Runner) -> list[str]:
    """Run each recorded cleanup; name each connector that could not finish."""
    return [
        f"{item['server']} objects with label {item['label']}"
        for item in record.get("cleanup", [])
        if runner(item["command"], item["environment"]) != 0
    ]


def _private(path: Path) -> Path:
    path.mkdir(parents=True, mode=0o700)
    path.chmod(0o700)
    return path


def _git(folder: Path, home: Path, *arguments: str) -> None:
    """One git command that reads no configuration of the person and runs no hook."""
    subprocess.run(  # nosec B603 B607 - fixed argv, no shell
        ["git", "-c", "core.hooksPath=/dev/null", "-C", str(folder), *arguments],
        env={
            "PATH": os.defpath,
            "HOME": str(home),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_NAME": "arbora-city",
            "GIT_AUTHOR_EMAIL": "arbora-city@localhost",
            "GIT_COMMITTER_NAME": "arbora-city",
            "GIT_COMMITTER_EMAIL": "arbora-city@localhost",
        },
        check=True,
        stdout=2,
    )


def _demo_repository(folder: Path, home: Path) -> None:
    _private(folder)
    (folder / "README.md").write_text(
        f"# {folder.name}\n\nA small repository of this arbora-city run.\n",
        encoding="utf-8",
    )
    _git(folder, home, "init", "--quiet", "--initial-branch=main")
    _git(folder, home, "add", "--", "README.md")
    _git(folder, home, "commit", "--quiet", "--message", "Start the demo repository")


def prepare(entries: Iterable[BaseEntry], run: BaseRun) -> None:
    """Make the private folders of the run anew, and the demo repositories an entry asks for."""
    shutil.rmtree(run.folder, ignore_errors=True)
    for entry in entries:
        home = _private(run.home(entry))
        files = _private(run.files(entry))
        for number in range(1, entry.repositories + 1):
            _demo_repository(files / f"demo-{number}", home)


__all__ = [
    "BASE_DIR",
    "BaseRun",
    "Runner",
    "base_command",
    "base_environment",
    "cleanups",
    "failed_cleanups",
    "prepare",
]
