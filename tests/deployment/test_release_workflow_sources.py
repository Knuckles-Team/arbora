"""Structural contracts of the release workflow, derived from their sources of truth.

The workflow's own pins (tool versions, gate tooling commits) are the single
place a revision is recorded; these tests check that each pin is immutable and
wired in the right order, never that it equals a copy kept here. Every runtime
dependency installs from PyPI, so the workflow checks out no sibling source.
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).parents[2]
SHA = re.compile(r"[0-9a-f]{40}")
PRE_COMMIT_RUN = 'pre-commit run --config "$PINNED_PRECOMMIT"'


def _workflow() -> dict[Any, Any]:
    """The read-only checks (gates, build, install smoke)."""
    path = ROOT / ".github" / "workflows" / "checks.yml"
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _release() -> dict[Any, Any]:
    """The tag-only publish workflow that calls the checks first."""
    path = ROOT / ".github" / "workflows" / "release.yml"
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _gate_steps() -> list[dict[str, Any]]:
    return _workflow()["jobs"]["gates"]["steps"]


def _step_index(steps: list[dict[str, Any]], needle: str) -> int:
    return next(i for i, step in enumerate(steps) if needle in step.get("run", ""))


def _declared_paths() -> set[str]:
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    return {
        value["path"]
        for value in pyproject["tool"]["uv"]["sources"].values()
        if "path" in value
    }


def _locked_paths() -> set[str]:
    locked = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    return {
        package["source"]["editable"]
        for package in locked["package"]
        if "editable" in package.get("source", {})
    }


def _manual_hook_ids() -> set[str]:
    config = yaml.safe_load(
        (ROOT / ".pre-commit-config.yaml").read_text(encoding="utf-8")
    )
    return {
        hook["id"]
        for repo in config["repos"]
        for hook in repo["hooks"]
        if "manual" in hook.get("stages", [])
    }


def _manual_hooks_named(commands: str) -> set[str]:
    named = set(
        re.findall(
            re.escape(PRE_COMMIT_RUN) + r" ([a-z][a-z-]*) --hook-stage manual",
            commands,
        )
    )
    for group in re.findall(r"for hook in ([a-z -]+); do", commands):
        named |= set(group.split())
    return named


def test_release_builds_from_this_repository_and_pypi_only() -> None:
    """No sibling source is checked out; every locked package is an index install."""
    workflow = _workflow()
    product_checkouts = [
        (name, step["with"].get("repository"))
        for name, job in workflow["jobs"].items()
        for step in job["steps"]
        if step.get("uses", "").startswith("actions/checkout@")
        and step.get("with", {}).get("repository")
        not in (None, "Knuckles-Team/repository-manager")
    ]
    assert product_checkouts == []
    text = (ROOT / ".github" / "workflows" / "checks.yml").read_text(encoding="utf-8")
    for retired in (
        "meristem",
        "scion-sdk",
        "overstory",
        "medulla",
    ):
        assert f"repository: Knuckles-Team/{retired}" not in text
    assert _declared_paths() == set()
    # "." is this checkout itself; nothing else is an editable path install.
    assert _locked_paths() == {"."}


def test_every_uvx_runs_after_a_pinned_uv() -> None:
    for name, job in _workflow()["jobs"].items():
        steps = job["steps"]
        uvx = [i for i, step in enumerate(steps) if "uvx " in step.get("run", "")]
        if not uvx:
            continue
        setup = next(
            i
            for i, step in enumerate(steps)
            if "astral-sh/setup-uv@" in step.get("uses", "")
        )
        assert setup < min(uvx), name
        assert re.fullmatch(r"\d+\.\d+\.\d+", steps[setup]["with"]["version"]), name


def test_one_python_version_is_pinned_for_every_job() -> None:
    # actions/setup-python's downloaded CPython build needs AVX2 and crashes
    # on the AVX2-free homelab self-hosted runner `build` may land on, so the
    # pin lives on the astral-sh/setup-uv step instead (its
    # python-build-standalone download has no such requirement); either
    # action's python-version counts here, so this still catches a second,
    # inconsistent pin however it is set.
    versions = {
        step["with"]["python-version"]
        for job in _workflow()["jobs"].values()
        for step in job["steps"]
        if "actions/setup-python@" in step.get("uses", "")
        or "astral-sh/setup-uv@" in step.get("uses", "")
        if "python-version" in step.get("with", {})
    }

    # scripts/bootstrap.sh reads the same pin from .python-version.
    assert len(versions) == 1
    pin = (
        (Path(__file__).parents[2] / ".python-version")
        .read_text(encoding="utf-8")
        .strip()
    )
    assert versions.pop() == pin == "3.14"


def test_gates_run_the_repository_pre_commit_configuration() -> None:
    steps = _gate_steps()
    commands = "\n".join(step.get("run", "") for step in steps)

    # Main, nightly and tags run every file; ci.yml's pull-request gates are
    # diff-scoped (tests/deployment/test_ci_workflow.py).
    assert f"{PRE_COMMIT_RUN} $range --show-diff-on-failure" in commands
    assert f"{PRE_COMMIT_RUN} $range --hook-stage pre-push" in commands
    assert "--from-ref" not in commands
    assert 'range="--all-files"' in commands
    assert {"pytest", "mypy-env"} <= _manual_hooks_named(commands)
    # The full suite runs only after the environment it needs is synced.
    assert _step_index(steps, "uv sync --frozen") < _step_index(steps, "pytest")


def test_every_manual_hook_ci_names_is_defined() -> None:
    commands = "\n".join(
        step.get("run", "")
        for job in _workflow()["jobs"].values()
        for step in job["steps"]
    )

    assert _manual_hooks_named(commands) <= _manual_hook_ids()


def test_engine_installs_from_the_locked_wheel_not_a_source_overlay() -> None:
    steps = _gate_steps()
    sync = steps[_step_index(steps, "uv sync --frozen")]["run"]
    verify = steps[_step_index(steps, "medulla.numeric")]["run"]
    commands = "\n".join(step.get("run", "") for step in steps)

    assert "--no-install-package" not in sync
    assert "PYTHONPATH" not in commands
    assert "build_numeric_kernel" not in commands
    assert not any("Swatinem/rust-cache@" in step.get("uses", "") for step in steps)
    assert 'read_text("direct_url.json")' in verify
    assert _step_index(steps, "uv sync --frozen") < steps.index(
        steps[_step_index(steps, "medulla.numeric")]
    )


def test_release_dependency_readiness_reports_on_tag_builds_only() -> None:
    workflow = _workflow()
    steps = workflow["jobs"]["gates"]["steps"]
    checkout = next(
        step
        for step in steps
        if step.get("name") == "Checkout pinned release-readiness implementation"
    )
    readiness = next(
        step
        for step in steps
        if step.get("name") == "Release dependency readiness (advisory, report-only)"
    )

    assert checkout["with"]["repository"] == "Knuckles-Team/repository-manager"
    assert SHA.fullmatch(checkout["with"]["ref"])
    assert checkout["with"]["persist-credentials"] is False
    assert checkout["if"] == readiness["if"] == "startsWith(github.ref, 'refs/tags/v')"
    assert steps.index(checkout) < steps.index(readiness)
    # Advisory (operator gate cut): it reports and never blocks the build.
    assert checkout["continue-on-error"] is True
    assert readiness["continue-on-error"] is True
    assert "scripts/local_hook.sh dependency-readiness" in readiness["run"]
    assert "ln -s" not in readiness["run"]
    hook = (ROOT / "scripts" / "local_hook.sh").read_text(encoding="utf-8")
    assert "uv run --no-project --no-sources" in hook
    assert workflow["jobs"]["build"]["needs"] == ["gates"]


def test_checks_leave_concurrency_to_the_caller_and_a_publish_is_never_cancelled() -> (
    None
):
    # A called workflow that sets the caller's group would deadlock the call.
    assert "concurrency" not in _workflow()
    concurrency = _release()["concurrency"]
    assert "pull_request" not in concurrency["group"]
    assert concurrency["cancel-in-progress"] is False


def _locked_wheel_platforms(package: str) -> set[str]:
    locked = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    entry = next(item for item in locked["package"] if item["name"] == package)
    tags = {wheel["url"].rsplit("-", 1)[-1] for wheel in entry["wheels"]}
    platforms = set()
    for tag in tags:
        if "manylinux" in tag:
            platforms.add("linux-x86_64" if "x86_64" in tag else "linux-aarch64")
        elif "macosx" in tag:
            platforms.add("macos-aarch64" if "arm64" in tag else "macos-x86_64")
        elif "win" in tag:
            platforms.add("windows-x86_64" if "amd64" in tag else "windows-aarch64")
    return platforms


# spec: ARBORA-RELEASE-R001.3
def test_install_smoke_covers_exactly_the_engine_wheel_platforms() -> None:
    jobs = _workflow()["jobs"]
    smoke = jobs["install-smoke"]
    legs = smoke["strategy"]["matrix"]["include"]

    # The legs are derived from the pinned engine's published wheels: every
    # platform medulla ships a wheel for has a leg, and
    # no leg needs a wheel that does not exist.
    shipped = _locked_wheel_platforms("medulla")
    assert shipped, "uv.lock must pin engine wheels"
    names = [leg["name"] for leg in legs]
    assert len(names) == len(set(names))
    assert set(names) == shipped
    # Every leg gates the release: none is optional or allowed to fail.
    assert "continue-on-error" not in smoke
    assert not any("optional" in leg for leg in legs)
    assert smoke["strategy"]["fail-fast"] is False
    assert smoke["needs"] == ["build"]
    assert "checks" in _release()["jobs"]["publish-pypi"]["needs"]

    commands = "\n".join(step.get("run", "") for step in smoke["steps"])
    assert "uv export --frozen" in commands
    assert "--require-hashes --no-deps" in commands
    assert "--index-url https://pypi.org/simple" in commands
    assert "--no-deps dist/arbora-*.whl" in commands
    assert 'read_text("direct_url.json") is None' in commands


def test_github_release_links_the_published_pypi_version() -> None:
    release = _release()["jobs"]["github-release"]
    assert release["needs"] == ["publish-pypi"]
    notes = next(
        step for step in release["steps"] if step["name"] == "Write release notes"
    )
    assert "https://pypi.org/project/arbora/$version/" in notes["run"]
    assert 'pip install \\"arbora[overstory]==$version\\"' in notes["run"]


def test_release_eg_resolves_from_the_package_index_as_wheels() -> None:
    locked = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    eg = next(package for package in locked["package"] if package["name"] == "medulla")
    assert eg["source"] == {"registry": "https://pypi.org/simple"}
    assert eg.get("wheels")
    # EG 2.27.3 also publishes an sdist; the lock records it, but uv never
    # builds the engine from source.
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    no_build = set(project["tool"]["uv"].get("no-build-package", ()))
    assert "medulla" in no_build


def test_installed_sdk_contains_schema_disclosure_contract() -> None:
    """The SDK installs from the package index; read the installed module."""
    import ast
    import importlib.util

    spec = importlib.util.find_spec("scion_sdk.mcp.schema_disclosure")
    assert spec is not None and spec.origin is not None
    source = Path(spec.origin).read_text(encoding="utf-8")
    names = {
        node.name
        for node in ast.parse(source).body
        if isinstance(node, (ast.FunctionDef, ast.ClassDef))
    }
    names |= {
        alias.asname or alias.name
        for node in ast.parse(source).body
        if isinstance(node, ast.ImportFrom)
        for alias in node.names
    }
    assert {"SchemaManifest", "reconstruct_schema"} <= names


#: The one step of the read-only checks that reads a secret: the names that no public
#: file may contain. They are a secret so that no log shows them, and the privacy hook
#: refuses to run without them. The workflow never runs on a pull request.
SECRET_READER = (
    "gates",
    "Commit- and push-stage hooks (.pre-commit-config.yaml)",
    {"PROHIBITED_IDENTITY_CATALOG": "${{ secrets.PROHIBITED_IDENTITY_CATALOG }}"},
)


def _secret_readers(workflow: dict) -> list[tuple[str, str, dict]]:
    return [
        (job, step["name"], step["env"])
        for job, body in workflow["jobs"].items()
        for step in body["steps"]
        if "secrets." in yaml.safe_dump(step)
    ]


def test_checks_never_run_on_pull_requests():
    workflow = _workflow()
    jobs = workflow["jobs"]
    # checks.yml is only ever called; it has no trigger of its own.
    assert set(workflow[True]) == {"workflow_call"}
    assert workflow["permissions"] == {"contents": "read"}
    assert "scanner-quality" not in jobs
    assert "if" not in jobs["build"]
    assert jobs["build"]["needs"] == ["gates"]
    build_commands = "\n".join(step.get("run", "") for step in jobs["build"]["steps"])
    assert "uv build --out-dir dist" in build_commands
    assert "wheel_boot_check.py contents" in build_commands
    assert "if" not in jobs["install-smoke"]
    # The job with the identity list runs the tree's code: never for a pull request.
    assert jobs["gates"]["if"] == "github.event_name != 'pull_request'"
    # Nothing in the read-only checks can publish or write.
    text = (ROOT / ".github" / "workflows" / "checks.yml").read_text(encoding="utf-8")
    assert "uv publish" not in text
    assert _secret_readers(workflow) == [SECRET_READER] and text.count("secrets.") == 1
    assert "write" not in yaml.safe_dump(
        [workflow["permissions"], *(job.get("permissions") for job in jobs.values())]
    )
    assert not {"publish-pypi", "github-release"} & set(jobs)


def test_only_a_v_tag_or_manual_dispatch_publishes() -> None:
    release = _release()
    jobs = release["jobs"]
    assert set(release[True]) == {"push", "workflow_dispatch"}
    assert release[True]["push"] == {"tags": ["v*"]}
    assert release["permissions"] == {"contents": "read"}
    assert jobs["checks"]["uses"] == "./.github/workflows/checks.yml"
    assert jobs["checks"]["permissions"] == {"contents": "read"}
    assert (
        jobs["publish-pypi"]["if"]
        == "github.ref_type == 'tag' && startsWith(github.ref_name, 'v')"
    )
    assert jobs["github-release"]["if"] == jobs["publish-pypi"]["if"]
    assert jobs["github-release"]["permissions"] == {"contents": "write"}
    # Only the release job holds write; publish-pypi does not.
    assert "permissions" not in jobs["publish-pypi"]


# spec: ARBORA-RELEASE-R003.11
def test_nothing_is_published_before_the_connectors_survive_their_restarts() -> None:
    jobs = _release()["jobs"]
    assert set(jobs["publish-pypi"]["needs"]) == {"checks", "connector-restarts"}
    gate = jobs["connector-restarts"]
    assert "if" not in gate and "continue-on-error" not in gate
    runs = "\n".join(step.get("run", "") for step in gate["steps"])
    assert "dist/arbora-*.whl" in runs
    assert "tests/test_real_boot_connectors.py" in runs
    assert "skipped == 0" in runs


# spec: ARBORA-RELEASE-R001.1
def test_tag_publishes_wheel_and_sdist() -> None:
    jobs = _workflow()["jobs"]
    release_jobs = _release()["jobs"]
    build_runs = [step.get("run", "") for step in jobs["build"]["steps"]]
    assert any(
        run.startswith("uv build") and "--wheel" not in run and "--sdist" not in run
        for run in build_runs
    ), "build must make both the wheel and the sdist"
    upload = next(
        step
        for step in jobs["build"]["steps"]
        if str(step.get("uses", "")).startswith("actions/upload-artifact")
        and step["with"]["name"] == "arbora-wheel"
    )
    assert "dist/arbora-*.whl" in upload["with"]["path"]
    assert "dist/arbora-*.tar.gz" in upload["with"]["path"]
    publish = release_jobs["publish-pypi"]
    assert "github.ref_type == 'tag'" in publish["if"]
    command = next(
        step["run"] for step in publish["steps"] if "uv publish" in step.get("run", "")
    )
    assert "dist/arbora-*.whl" in command and "dist/arbora-*.tar.gz" in command


# spec: ARBORA-RELEASE-R001.1
def test_prerelease_tag_is_never_the_latest_github_release() -> None:
    steps = _release()["jobs"]["github-release"]["steps"]
    run = next(s["run"] for s in steps if "gh release create" in s.get("run", ""))
    assert "*dev*" in run and "--prerelease" in run
    assert "--latest \\" not in run


# spec: ARBORA-RELEASE-R001.2
def test_published_base_is_set_only_from_a_real_previous_push() -> None:
    step = next(
        step
        for step in _gate_steps()
        if step.get("name") == "Resolve the published base"
    )
    run = step["run"]
    assert "rev-list --max-parents=0" not in run, "no root-commit fallback"
    guard, _, rest = run.partition('echo "PRE_COMMIT_FROM_REF=$BASE"')
    assert rest, "the step still exports the base from a real previous push"
    assert 'if [ -n "${BASE:-}" ]' in guard
    assert "0000000000000000000000000000000000000000" in guard
    assert 'git cat-file -e "$BASE"' in guard
    assert run.count("PRE_COMMIT_FROM_REF=") == 1
