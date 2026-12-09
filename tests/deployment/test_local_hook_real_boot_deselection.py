"""The pull-request full-suite run never boots a real stack (ARBORA-DEPLOY-R011).

The gates workflow's full-suite branch calls ``scripts/local_hook.sh pytest``
with no arguments, and the workflow file is pinned verbatim by the
release-workflow source tests. The hook itself keys the pull-request event and
adds the deselection the pull-request subset branch already passes explicitly,
so a pull request never runs the real_boot boots while main and nightly keep
running them. These tests capture the hook's arguments under a capturing fake
``uv`` (the stub-capture precedent of the static-scope tests) and prove the
deselection expression live against the real marker registry.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
LOCAL_HOOK = ROOT / "scripts" / "local_hook.sh"
REAL_BOOT_MODULE = "tests/test_real_boot.py"
LOOPBACK_PROOF = (
    "tests/deployment/test_sandbox_loopback.py"
    "::test_every_listener_of_a_running_sandbox_is_loopback"
)

pytestmark = pytest.mark.spec("ARBORA-DEPLOY-R011")


def _captured_arguments(tmp_path: Path, event_name: str | None) -> list[str]:
    """The arguments the real hook builds, under a capturing fake ``uv``."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    capture = tmp_path / "pytest-arguments.txt"
    fake_uv = bin_dir / "uv"
    fake_uv.write_text(
        '#!/bin/bash\nprintf "%s\\n" "$@" > "$CAPTURE"\n', encoding="utf-8"
    )
    fake_uv.chmod(0o700)
    environment = {
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "CAPTURE": str(capture),
    }
    if event_name is not None:
        environment["GITHUB_EVENT_NAME"] = event_name
    done = subprocess.run(
        ["bash", str(LOCAL_HOOK), "pytest"],
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert done.returncode == 0, done.stderr
    return capture.read_text(encoding="utf-8").splitlines()


def _collected(marker: str, target: str) -> int:
    """How many tests a live marker expression selects for one target."""
    done = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "--collect-only",
            "-q",
            "-p",
            "no:cacheprovider",
            "-m",
            marker,
            target,
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
        timeout=35,
    )
    # 5 is pytest's "collected nothing" — the deselection's positive result.
    assert done.returncode in (0, 5), done.stderr
    return sum(
        int(line.rsplit(": ", 1)[1])
        for line in done.stdout.splitlines()
        if line.startswith("tests/") and ": " in line
    )


def test_pull_request_full_run_deselects_the_real_boot_tests(
    tmp_path: Path,
) -> None:
    assert _captured_arguments(tmp_path, "pull_request") == [
        "run",
        "--no-sync",
        "python",
        "-m",
        "pytest",
        "-n",
        "6",
        "-m",
        "not real_boot",
    ]


@pytest.mark.parametrize("event_name", ["push", "schedule", None])
def test_every_other_context_keeps_the_full_suite(
    tmp_path: Path, event_name: str | None
) -> None:
    assert _captured_arguments(tmp_path, event_name) == [
        "run",
        "--no-sync",
        "python",
        "-m",
        "pytest",
        "-n",
        "6",
    ]


def test_the_deselection_expression_selects_no_real_boot_test() -> None:
    assert _collected("not real_boot", REAL_BOOT_MODULE) == 0
    assert _collected("not real_boot", LOOPBACK_PROOF) == 0
    # The marker is not vacuous: the same registry selects the boots.
    assert _collected("real_boot", REAL_BOOT_MODULE) > 0
