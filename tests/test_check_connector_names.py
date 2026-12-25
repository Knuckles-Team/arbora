"""The connector-name gate derives its names from the registry and catches a planted name.

ARBORA-FLEET-R124.
"""

from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "check_connector_names.py"

REGISTRY = """\
subdirectories:
  connectors:
    repositories:
      - url: https://example.invalid/org/{repo}.git
      - url: https://example.invalid/org/other-repo.git
        mcp_server: {server}
"""


def _gate() -> object:
    spec = importlib.util.spec_from_file_location("check_connector_names", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _registry(tmp_path: Path, repo: str, server: str) -> Path:
    path = tmp_path / "workspace.yml"
    path.write_text(REGISTRY.format(repo=repo, server=server), encoding="utf-8")
    return path


def _tree(tmp_path: Path) -> Path:
    """A tree of its own with the gate and its registry reader.

    A file planted into the real tree would be seen by every test that reads the
    package at the same time.
    """
    tree = tmp_path / "tree"
    for source in (SCRIPT, ROOT / "arbora" / "fleet" / "coverage.py"):
        copy = tree / source.relative_to(ROOT)
        copy.parent.mkdir(parents=True)
        shutil.copy(source, copy)
    return tree


def _run(tree: Path, registry: Path, *paths: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "ARBORA_CONNECTOR_REGISTRY": str(registry), "CI": ""}
    return subprocess.run(
        [sys.executable, str(tree / SCRIPT.relative_to(ROOT)), *paths],
        cwd=tree,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.spec("ARBORA-FLEET-R124")
def test_a_planted_name_fails_and_the_name_comes_from_the_registry(
    tmp_path: Path,
) -> None:
    tree = _tree(tmp_path)
    probe = "arbora/_planted_probe.py"
    (tree / probe).write_text(
        'SERVER = "zz-planted-mcp"\n"""not a docstring"""\n', "utf-8"
    )
    registered = _run(tree, _registry(tmp_path, "zz-planted-mcp", "zz-other"), probe)
    assert registered.returncode == 1
    assert "'zz-planted-mcp'" in registered.stderr
    assert "_planted_probe.py:1" in registered.stderr
    # The same literal in a tree whose registry does not hold it is not a finding:
    # the forbidden names are the registry's, not a list kept here.
    unregistered = _run(tree, _registry(tmp_path, "zz-else-mcp", "zz-other"), probe)
    assert unregistered.returncode == 0, unregistered.stderr
    # A server id given by ``mcp_server`` is forbidden too.
    renamed = _run(tree, _registry(tmp_path, "zz-else-mcp", "zz-planted-mcp"), probe)
    assert renamed.returncode == 1


@pytest.mark.spec("ARBORA-FLEET-R124")
def test_docstrings_and_longer_tokens_are_not_findings(tmp_path: Path) -> None:
    gate = _gate()
    names = gate.forbidden_names(["zz-planted-mcp"])  # type: ignore[attr-defined]
    pattern = gate._matcher(names)  # type: ignore[attr-defined]
    source = (
        '"""zz-planted-mcp in the module docstring."""\n'
        "def f():\n"
        '    """zz-planted-mcp in a function docstring."""\n'
        '    return ["zz-planted-mcp-extra", "azz-planted-mcp", "zz-planted-mcp"]\n'
    )
    hits = list(gate.findings(source, pattern, names))  # type: ignore[attr-defined]
    assert hits == [(4, "zz-planted-mcp")]


@pytest.mark.spec("ARBORA-FLEET-R124")
def test_a_missing_registry_fails_the_gate_and_is_said_on_a_plain_commit(
    tmp_path: Path,
) -> None:
    # An explicit registry that does not exist falls through to the other locations;
    # point the lookup at nothing by hiding every candidate.
    env = {
        **os.environ,
        "ARBORA_CONNECTOR_REGISTRY": str(tmp_path / "absent.yml"),
        "ARBORA_CONFIG_DIR": str(tmp_path),
        "HOME": str(tmp_path),
        "CI": "",
    }
    env.pop("GIT_INDEX_FILE", None)
    commit = {"GIT_INDEX_FILE": ".git/index"}
    for told, code, said in (
        ({}, 2, "CANNOT RUN"),
        (commit, 0, "NOT RUN"),
        ({**commit, "CI": "true"}, 2, "CANNOT RUN"),
    ):
        ran = subprocess.run(
            [sys.executable, str(SCRIPT), "arbora/__init__.py"],
            cwd=ROOT,
            env={**env, **told},
            capture_output=True,
            text=True,
        )
        assert ran.returncode == code and said in ran.stderr, (told, ran.stderr)


@pytest.mark.spec("ARBORA-FLEET-R124")
def test_a_registered_repository_name_forbids_its_served_forms() -> None:
    gate = _gate()
    names = gate.forbidden_names(["zz-planted", "zz-served-mcp"])  # type: ignore[attr-defined]
    assert names == {
        "zz-planted": "zz-planted",
        "zz-planted-mcp": "zz-planted",
        "zz-planted-agent": "zz-planted",
        "zz-planted-api": "zz-planted",
        "zz-served-mcp": "zz-served-mcp",
    }


@pytest.mark.spec("ARBORA-FLEET-R124")
def test_the_listing_holds_every_module_on_disk_and_no_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    gate = _gate()
    # A checkout may hold a new file that git does not track yet, so this is a subset.
    tracked = subprocess.run(
        ["git", "ls-files", "arbora"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.splitlines()
    modules = {Path(p) for p in tracked if p.endswith(".py") and (ROOT / p).is_file()}
    assert modules
    assert modules <= set(gate.product_files([]))  # type: ignore[attr-defined]

    for name in (
        "arbora/b.py",
        "arbora/a/c.py",
        "arbora/a/notes.txt",
        "arbora/a/__pycache__/c.py",
        "tests/d.py",
    ):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("", encoding="utf-8")
    monkeypatch.setattr(gate, "ROOT", tmp_path)
    assert gate.product_files([]) == [  # type: ignore[attr-defined]
        Path("arbora/a/c.py"),
        Path("arbora/b.py"),
    ]
