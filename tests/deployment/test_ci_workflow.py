"""The pull-request workflow follows the fleet fast-PR standard."""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

import pytest
import yaml

ROOT = Path(__file__).parents[2]
WORKFLOWS = ROOT / ".github" / "workflows"


def _load(name: str) -> dict[Any, Any]:
    loaded: dict[Any, Any] = yaml.safe_load(
        (WORKFLOWS / name).read_text(encoding="utf-8")
    )
    return loaded


def _triggers(workflow: dict[Any, Any]) -> dict[str, Any]:
    """PyYAML (YAML 1.1) reads the bare `on:` key as the boolean True."""
    return cast("dict[str, Any]", workflow.get("on", workflow.get(True)))


def _ci() -> dict[Any, Any]:
    return _load("ci.yml")


def test_ci_triggers_and_caller_side_concurrency() -> None:
    workflow = _ci()
    triggers = _triggers(workflow)
    assert triggers["pull_request"] == {"branches": ["main"]}
    assert triggers["push"] == {"branches": ["main"]}
    assert "schedule" in triggers and "workflow_dispatch" in triggers
    # Only pull-request runs are cancelled by a newer push; main runs always finish.
    assert (
        workflow["concurrency"]["cancel-in-progress"]
        == "${{ github.event_name == 'pull_request' }}"
    )


def test_no_skip_companion_and_no_merge_workflow() -> None:
    assert not list(WORKFLOWS.glob("*-skip.yml"))
    assert not (WORKFLOWS / "auto_merge.yml").exists()


def test_ci_required_aggregates_every_blocking_job() -> None:
    jobs = _ci()["jobs"]
    required = jobs["ci-required"]
    assert required["name"] == "CI required"
    assert required["if"] == "always()"
    assert {"gates", "build", "main-checks"} <= set(required["needs"])
    # The ruleset's current check names keep reporting until it requires `CI required`.
    assert jobs["gates"]["name"] == "gates" and jobs["build"]["name"] == "build"


def test_pull_requests_run_only_fast_python_314_jobs() -> None:
    jobs = _ci()["jobs"]
    # Heavy checks run on main and nightly through checks.yml, never on a PR.
    assert jobs["main-checks"]["if"] == "github.event_name != 'pull_request'"
    assert jobs["main-checks"]["uses"] == "./.github/workflows/checks.yml"
    for name in ("gates", "build"):
        text = yaml.safe_dump(jobs[name])
        assert "3.12" not in text
    # FULL scope (dependency changes) runs the whole suite: 23m20s measured on main.
    assert jobs["gates"]["timeout-minutes"] <= 40
    assert jobs["build"]["timeout-minutes"] <= 10


def test_ci_never_writes_and_never_calls_the_release_workflow() -> None:
    text = (WORKFLOWS / "ci.yml").read_text(encoding="utf-8")
    assert "release.yml" not in yaml.safe_dump(_ci())
    assert "uses: ./.github/workflows/release.yml" not in text

    def permission_values(node: Any) -> list[Any]:
        found: list[Any] = []
        if isinstance(node, dict):
            for key, value in node.items():
                if key == "permissions":
                    found.append(value)
                found.extend(permission_values(value))
        elif isinstance(node, list):
            for item in node:
                found.extend(permission_values(item))
        return found

    granted = permission_values(_ci())
    assert granted and all(
        isinstance(grant, dict) and set(grant.values()) <= {"read", "none"}
        for grant in granted
    ), granted
    assert "write" not in yaml.safe_dump(granted)


@pytest.mark.spec("ARBORA-A2A-R021")
def test_a2a_admission_runs_from_clean_clone() -> None:
    jobs = _ci()["jobs"]
    job = jobs["a2a-admission-clean-clone"]
    assert job["name"] == "a2a-admission-clean-clone"
    assert job["needs"] == ["changes"] and "permissions" not in job
    assert job["runs-on"] == "ubuntu-latest"  # no homelab runner, no private network
    steps = job["steps"]
    clone = steps[0]
    assert clone["uses"].startswith("actions/checkout@")
    assert clone["with"] == {"path": "clean-clone", "persist-credentials": False}
    run = next(step for step in steps if step.get("working-directory"))
    assert run["working-directory"] == "clean-clone"
    assert "uv sync --frozen --extra test" in run["run"]
    assert (
        "pytest tests/a2a/test_admission.py tests/a2a/test_service_admission.py"
        in run["run"]
    )
    # The aggregate fails on a failed clean-clone run.
    assert "a2a-admission-clean-clone" in jobs["ci-required"]["needs"]
    # Every needs entry names a defined job.
    for name, definition in jobs.items():
        for need in definition.get("needs", []):
            assert need in jobs, (name, need)


@pytest.mark.spec("ARBORA-RELEASE-R001.4")
def test_hooks_and_tests_run_as_serialized_jobs_and_the_hook_cache_is_pruned() -> None:
    jobs = _ci()["jobs"]
    # The two jobs never run at once: tests waits for gates.
    assert jobs["tests"]["needs"] == ["changes", "freeze-gate-source", "gates"]
    assert "tests" not in jobs["gates"]["needs"]
    # The sandbox tests need network namespaces: the job runs GitHub-hosted.
    assert jobs["tests"]["runs-on"] == "ubuntu-latest"
    assert {"gates", "tests"} <= set(jobs["ci-required"]["needs"])
    assert (
        jobs["gates"]["timeout-minutes"] <= 40
        and jobs["tests"]["timeout-minutes"] <= 40
    )

    def step_names(job: dict[Any, Any]) -> list[str]:
        return [str(step.get("name", "")) for step in job["steps"]]

    assert not any(
        "Test suite" in n or "type check" in n for n in step_names(jobs["gates"])
    )
    assert not any("pre-commit environments" in n for n in step_names(jobs["tests"]))
    saving = [
        _ci()["jobs"]["gates"],
        _load("checks.yml")["jobs"]["gates"],
    ]
    for job in saving:
        names = step_names(job)
        assert names.index("Prune unused pre-commit environments") < min(
            i for i, n in enumerate(names) if "Save" in n and "pre-commit" in n
        )
    # The pull request seeds its own pruned cache; its re-runs restore it.
    assert "Save pre-commit environments" in step_names(_ci()["jobs"]["gates"])
    _assert_full_suite_job_is_github_hosted()


def _assert_full_suite_job_is_github_hosted() -> None:
    """The full-suite gates job (main, nightly, release tag) runs on
    GitHub-hosted ubuntu-latest: the real-sandbox execution-run tests need
    the network namespaces the self-hosted runner group does not provide
    (ARBORA-RELEASE-R001.4)."""
    checks_gates = _load("checks.yml")["jobs"]["gates"]
    assert checks_gates["runs-on"] == "ubuntu-latest"
    full_suite = [
        step
        for step in checks_gates["steps"]
        if "Full test suite" in step.get("name", "")
    ]
    assert len(full_suite) == 1 and "pytest --hook-stage manual" in full_suite[0]["run"]


def test_no_pull_request_job_that_runs_its_code_gets_a_secret() -> None:
    jobs = _ci()["jobs"]
    holders = {name for name, job in jobs.items() if "secrets." in yaml.safe_dump(job)}
    assert holders == {"privacy", "main-checks"}
    assert jobs["main-checks"]["if"] == "github.event_name != 'pull_request'"
    job = jobs["privacy"]
    assert job["needs"] == ["freeze-gate-source"]
    assert "privacy" in jobs["ci-required"]["needs"]
    checkout, _uv, check = job["steps"]
    assert checkout["with"] == {"path": "candidate", "persist-credentials": False}
    # The tree of the pull request is data: nothing starts in it or from it.
    assert check["working-directory"] == "${{ runner.temp }}"
    assert "uvx --no-config --from" in check["run"]
    assert "pipelines@${PIPELINES_REF}" in check["run"]
    assert check["run"].count("candidate") == 1
    assert '--root "$GITHUB_WORKSPACE/candidate"' in check["run"]
    # The hook command reads the tree's own declarations, which can name commands.
    assert "pipelines-hook" not in check["run"]
    assert "python -I -c" in check["run"]
