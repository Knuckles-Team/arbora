"""ARBORA-RELEASE-R001.6: the release builds through the one reproducible-build step."""

import os
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "release_build.sh"


@pytest.mark.spec("ARBORA-RELEASE-R001.6")
def test_the_release_build_exports_the_commit_and_calls_the_shared_step(tmp_path):
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    (repo / "scripts" / "release_build.sh").write_text(
        SCRIPT.read_text(encoding="utf-8"), encoding="utf-8"
    )
    (repo / "committed.txt").write_text("in the commit\n", encoding="utf-8")
    git = [
        "git",
        "-C",
        str(repo),
        "-c",
        "user.name=t",
        "-c",
        "user.email=t@example.org",
    ]
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run(
        [*git, "add", "--", "committed.txt", "scripts/release_build.sh"], check=True
    )
    subprocess.run([*git, "commit", "-q", "-m", "x"], check=True)
    (repo / "untracked.txt").write_text("never exported\n", encoding="utf-8")
    seen = tmp_path / "seen.txt"
    stub = tmp_path / "bin" / "pipelines-hook"
    stub.parent.mkdir()
    stub.write_text(
        f'#!/usr/bin/env bash\nprintf "%s\\n" "$@" > {seen}\nls "$4" >> {seen}\n',
        encoding="utf-8",
    )
    stub.chmod(0o755)
    env = {**os.environ, "PATH": f"{stub.parent}:{os.environ['PATH']}"}
    subprocess.run(
        [
            "bash",
            str(repo / "scripts" / "release_build.sh"),
            "HEAD",
            str(tmp_path / "out"),
        ],
        check=True,
        env=env,
    )
    lines = seen.read_text(encoding="utf-8").splitlines()
    assert lines[:2] == ["reproducible-build", "build"]
    assert lines[lines.index("--command") + 1] == (
        "python3 scripts/bundle_city_coverage.py"
        " && uv run --frozen --no-dev python scripts/prepare_start.py"
        " && uv run --frozen --no-dev connector-release-pack . --content"
        " && uv build --wheel --sdist --out-dir {out}"
    )
    assert "committed.txt" in lines and "untracked.txt" not in lines
