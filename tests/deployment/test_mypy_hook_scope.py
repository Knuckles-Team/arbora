"""The one mypy hook type-checks the test suite (ARBORA-DEPLOY-R004)."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
CONFIG = ROOT / ".pre-commit-config.yaml"
LOCAL_HOOK = ROOT / "scripts" / "local_hook.sh"


@pytest.mark.spec("ARBORA-DEPLOY-R004")
def test_mypy_hook_does_not_exclude_the_test_suite() -> None:
    config = yaml.safe_load(CONFIG.read_text(encoding="utf-8"))
    hooks = [
        hook
        for repo in config["repos"]
        for hook in repo["hooks"]
        if "mypy" in hook["id"]
    ]
    # One type check: the locked-environment hook. A second, isolated mypy
    # environment duplicated it and cost about two and a half minutes a run.
    assert [hook["id"] for hook in hooks] == ["mypy-env"]
    assert "tests" not in str(hooks[0].get("exclude", ""))
    assert "uv run --no-sync mypy arbora tests" in LOCAL_HOOK.read_text(
        encoding="utf-8"
    )
    assert "tests" not in str(config.get("exclude", ""))


@pytest.mark.spec("ARBORA-DEPLOY-R004.1")
@pytest.mark.parametrize("gate", ["mypy-env", "pytest", "dependency-readiness"])
@pytest.mark.parametrize("hosted", ["", "true"])
def test_a_gate_without_its_environment_fails(
    tmp_path: Path, gate: str, hosted: str
) -> None:
    """A clone with no environment and no sibling checkout, on any machine."""
    clone = tmp_path / "org" / "clone"
    clone.mkdir(parents=True)
    env = {"PATH": os.environ["PATH"], "HOME": str(tmp_path), "CI": hosted}
    subprocess.run(["git", "init", "-q", str(clone)], check=True, env=env)
    hook = shutil.copy(LOCAL_HOOK, clone / "local_hook.sh")
    ran = subprocess.run(
        ["bash", str(hook), gate], cwd=clone, env=env, capture_output=True, text=True
    )
    assert ran.returncode == 2, ran.stderr
    assert f"{gate}: CANNOT RUN: " in ran.stderr
