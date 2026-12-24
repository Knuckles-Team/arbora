"""A Python that arbora starts loads nothing from the current folder (ARBORA-HOST-R050)."""

from __future__ import annotations

import ast
import os
import re
import subprocess
from pathlib import Path

import pytest

import arbora
from arbora.core.own_python import installed_only, python_command
from arbora.mcp_server import own_packs

pytestmark = pytest.mark.spec("ARBORA-HOST-R050")
ROOT = Path(arbora.__file__).parent


@pytest.fixture
def foreign(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The current folder holds files that are named like libraries, and leave a mark."""
    mark = tmp_path / "ran"
    for name in ("msgpack", "pydantic", "json", "arbora"):
        planted = f"open({str(mark)!r}, 'w').close()\nraise SystemExit(7)\n"
        (tmp_path / f"{name}.py").write_text(planted)
    monkeypatch.chdir(tmp_path)
    return mark


@pytest.mark.parametrize("entry", ["", ".", "lib"])
async def test_a_file_in_the_current_folder_does_not_run_in_the_build_of_a_pack(
    foreign: Path, monkeypatch: pytest.MonkeyPatch, entry: str
) -> None:
    installed = str(ROOT.parent)
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join([entry, installed]))
    pack = await own_packs._build_in_child("scion-sdk")
    assert pack.connector == "scion-sdk" and pack.archive.data
    assert not foreign.exists()


def test_the_same_holds_for_every_python_that_arbora_starts(foreign: Path) -> None:
    plain = [part for part in python_command("-c", "import json") if part != "-P"]
    assert subprocess.run(plain, check=False).returncode == 7
    assert foreign.exists()
    assert (
        subprocess.run(python_command("-c", "import json"), check=False).returncode == 0
    )


def test_only_folders_with_a_full_path_stay_on_the_module_path() -> None:
    given = {"PATH": "/bin", "PYTHONPATH": os.pathsep.join(["", ".", "lib", "/opt"])}
    assert installed_only(given) == {"PATH": "/bin", "PYTHONPATH": "/opt"}
    assert installed_only({"PATH": "/bin", "PYTHONPATH": ""}) == {"PATH": "/bin"}


#: Who names the interpreter without starting it: its folder, or a shell script.
NAMES_THE_INTERPRETER = {
    "core/own_python.py",
    "deployment/preflight.py",
    "deployment/release_canary.py",
    "deployment/venv_autosync.py",
}
_SHELL = re.compile(r"(?:python3?|PY\"?) (?!-[PI] )-[mc] ")


def _starts(source: str) -> list[int]:
    """Lines with ``-m`` or ``-c`` in a command that is not made by ``python_command``."""
    commands = [
        (node.lineno, {p.value for p in node.elts if isinstance(p, ast.Constant)})
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.List | ast.Tuple)
    ]
    safe = {"-I", "-P", "kubectl"}
    return [
        line for line, parts in commands if {"-m", "-c"} & parts and not safe & parts
    ]


def test_no_other_place_starts_python() -> None:
    sources = {
        str(path.relative_to(ROOT)): path.read_text(encoding="utf-8")
        for path in ROOT.rglob("*.py")
    }
    naming = {name for name, text in sources.items() if "sys.executable" in text}
    assert naming == NAMES_THE_INTERPRETER
    assert {name: at for name, text in sources.items() if (at := _starts(text))} == {}
    script = sources["deployment/venv_autosync.py"]
    assert '"$PY" -P -m ' in script and not _SHELL.search(script)


def test_what_a_child_hands_over_runs_no_code() -> None:
    importing = re.compile(r"^\s*(?:import|from) (?:pickle|marshal|shelve)\b", re.M)
    found = [p for p in ROOT.rglob("*.py") if importing.search(p.read_text("utf-8"))]
    assert found == []
