"""How many cores arbora may use (ARBORA-HOST-R052.1)."""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from arbora.core.compute_capacity import (
    HEALTH_PROBE,
    READ_AGAIN_S,
    ComputeCapacity,
    cores_of_groups,
)
from arbora.mcp_server.server import _report_cores
from arbora.observability.runtime_health import collect_health
from arbora.observability.state import build_health_state

pytestmark = pytest.mark.spec("ARBORA-HOST-R052.1")


@pytest.fixture
def groups(tmp_path, monkeypatch):
    """Control groups in a folder: ``write({"a": "200000 100000"}, own="0::/a/b")``."""
    monkeypatch.setattr(sys, "platform", "linux")
    root, own = tmp_path / "groups", tmp_path / "own"
    root.mkdir()

    def write(quotas: dict[str, str], group: str) -> int | None:
        for folder, text in quotas.items():
            (root / folder).mkdir(parents=True, exist_ok=True)
            (root / folder / "cpu.max").write_text(text)
        own.write_text(group)
        return cores_of_groups(own, root)

    write.root = root  # type: ignore[attr-defined]
    return write


def _cores(capacity: ComputeCapacity) -> object:
    detail = capacity.probe()["detail"]
    assert isinstance(detail, dict)
    return detail["cores"]


@pytest.mark.parametrize(
    ("affinity", "quota", "limit"), [(4, 6, 4), (16, 4, 4), (16, None, 16), (1, 4, 1)]
)
def test_the_limit_is_the_smaller_of_affinity_and_quota(
    affinity: int, quota: int | None, limit: int
) -> None:
    capacity = ComputeCapacity(affinity=lambda: affinity, groups=lambda: quota)
    assert _cores(capacity) == limit


def test_a_changed_quota_is_seen_after_some_seconds() -> None:
    now, quota = [0.0], [4]
    capacity = ComputeCapacity(
        affinity=lambda: 64, groups=lambda: quota[0], clock=lambda: now[0]
    )
    assert _cores(capacity) == 4
    quota[0] = 2
    assert _cores(capacity) == 4  # not read for every report
    now[0] += READ_AGAIN_S
    assert _cores(capacity) == 2


def test_every_group_above_the_process_counts(groups) -> None:
    quotas = {"a/b/c": "max 100000", "a/b": "800000 100000", "a": "350000 100000"}
    assert groups(quotas, "0::/a/b/c\n") == 3
    assert groups({"": "200000 100000"}, "0::/a/b/c\n") == 2


def test_a_part_of_a_core_is_not_a_core_and_one_always_stays(groups) -> None:
    assert groups({"a": "190000 100000"}, "0::/a\n") == 1
    assert groups({"a": "20000 100000"}, "0::/a\n") == 1


def test_a_group_without_a_quota_does_not_limit(groups) -> None:
    (groups.root / "a").mkdir()
    assert groups({}, "0::/a\n") is None  # the folder has no file for a quota
    assert groups({"a": "max 100000"}, "0::/a\n") is None


@pytest.mark.parametrize(
    "text", ["", "400000", "many 100000", "0 100000", "-1 100000", "400000 0", "1 2 3"]
)
def test_an_unreadable_quota_is_one_core(groups, text: str) -> None:
    assert groups({"a": text}, "0::/a\n") == 1


@pytest.mark.parametrize(
    "own",
    [
        "",  # no group named
        "0::/not/there\n",  # the folder is not visible here
        "0::/../other\n",  # outside of what the process sees
        "4:cpu,cpuacct:/a\n0::/a\n",  # the quota lies in an older hierarchy
        "no colon\n",
    ],
)
def test_a_group_that_can_not_be_found_is_one_core(groups, own: str) -> None:
    assert groups({"a": "400000 100000"}, own) == 1


def test_a_missing_or_forbidden_file_is_one_core(groups, tmp_path: Path) -> None:
    assert cores_of_groups(tmp_path / "absent", groups.root) == 1
    (groups.root / "a" / "cpu.max").mkdir(parents=True)  # reading it is an error
    assert groups({}, "0::/a\n") == 1


def test_a_system_without_control_groups_has_no_quota(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(sys, "platform", "darwin")
    assert cores_of_groups(tmp_path / "absent", tmp_path) is None


def test_the_health_report_says_what_sets_the_limit() -> None:
    health = build_health_state()
    _report_cores(SimpleNamespace(observability=SimpleNamespace(health=health)))
    checks = {c["name"]: c for c in collect_health(health=health)["checks"]}
    detail = checks[HEALTH_PROBE]["detail"]
    assert detail["cores"] == max(1, min(detail["allowed_by"].values()))
    assert "affinity" in detail["allowed_by"]
