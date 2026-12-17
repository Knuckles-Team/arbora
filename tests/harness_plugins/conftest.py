"""Fixtures of the harness plugin tests: a loopback home and fixture skills."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

import arbora
from arbora.core import always_on

ENDPOINT = "https://door.example.test"

#: The checkout under test. A child interpreter started from another directory
#: would import whichever arbora its environment installed, which may be another
#: checkout; the console helpers put this one first on its path.
SOURCE_ROOT = Path(arbora.__file__).parent.parent

#: The ``arbora`` console script, run by this interpreter.
CONSOLE = (
    sys.executable,
    "-c",
    "import sys; from arbora.console import main; sys.argv[0] = 'arbora'; main()",
)


def console_env(env: dict[str, str]) -> dict[str, str]:
    """``env`` for a console child, importing arbora from the checkout under test."""
    path = [str(SOURCE_ROOT), *filter(None, [env.get("PYTHONPATH")])]
    return {**env, "PYTHONPATH": os.pathsep.join(path)}


def write_skill(root: Path, name: str, body: str = "Use the door.") -> Path:
    path = root / name / "SKILL.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"---\nname: {name}\ndescription: {name} skill\n---\n\n{body}\n")
    return path


@pytest.fixture
def skill_root(tmp_path: Path) -> Path:
    root = tmp_path / "content" / "skills"
    for name in (*always_on.names(), "session-handoff", "extra-skill"):
        write_skill(root, name)
    return root


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, skill_root: Path) -> Path:
    """An isolated home: config, cache and harness dirs all under ``tmp_path``."""
    root = tmp_path / "home"
    root.mkdir()
    for key, rel in {
        "HOME": "",
        "XDG_CONFIG_HOME": ".config",
        "XDG_CACHE_HOME": ".cache",
        "XDG_DATA_HOME": ".local/share",
        "XDG_STATE_HOME": ".local/state",
    }.items():
        monkeypatch.setenv(key, str(root / rel) if rel else str(root))
    monkeypatch.delenv("ARBORA_CONFIG_DIR", raising=False)
    monkeypatch.delenv("ARBORA_PUBLIC_URL", raising=False)
    monkeypatch.setenv("ARBORA_PLUGIN_SKILL_ROOTS", str(skill_root))
    monkeypatch.setenv("ARBORA_PLUGIN_FILE_STORE", "1")
    monkeypatch.chdir(root)
    return root


def always_on_skill_files() -> list[str]:
    """The ``SKILL.md`` path of every always-on skill inside a bundle, sorted."""
    return [f"skills/{n}/SKILL.md" for n in sorted(always_on.names())]
