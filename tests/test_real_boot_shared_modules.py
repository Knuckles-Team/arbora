"""No package of a real start is loaded by two threads (ARBORA-HOST-R042.1)."""

from __future__ import annotations

import json
import sys
import time
from collections import defaultdict
from pathlib import Path

import pytest

from tests import test_real_boot
from tests.test_real_boot import (
    BOOT_TIMEOUT_S,
    _booted_stack,
    _free_port,
    _wait,
    pytestmark,
)

__all__ = ["pytestmark"]

#: After this time without an import the start has loaded what it needs.
QUIET_S = 5.0

Load = tuple[str, str, float, float]


def _with_packages(name: str) -> list[str]:
    steps = name.split(".")
    return [".".join(steps[:length]) for length in range(1, len(steps) + 1)]


def _shared(loads: list[Load]) -> dict[str, dict[str, list[str]]]:
    """Each package that two threads load, and what each of them loads of it.

    A package that was whole before another thread loaded its first module is safe.
    """
    began = min(start for _, thread, start, _ in loads if thread != "MainThread")
    late = [load for load in loads if load[3] > began]
    unfinished = {name for name, *_ in late}
    parts: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
    for name, thread, *_ in late:
        for package in unfinished.intersection(_with_packages(name)):
            parts[package][thread].append(name)
    return {name: dict(told) for name, told in parts.items() if len(told) > 1}


@pytest.mark.spec("ARBORA-HOST-R042.1")
def test_a_package_that_two_threads_load_is_found() -> None:
    loads: list[Load] = [
        ("whole", "MainThread", 0.0, 1.0),
        ("whole.a", "MainThread", 5.0, 6.0),
        ("whole.b", "other", 2.0, 3.0),
        ("torn", "MainThread", 5.0, 7.0),
        ("torn.part", "other", 5.5, 6.0),
    ]
    assert _shared(loads) == {
        "torn": {"MainThread": ["torn"], "other": ["torn.part"]},
    }


@pytest.mark.spec("ARBORA-HOST-R042.1")
def test_no_two_threads_of_a_start_load_the_same_package(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Whoever moves an import to a later moment sees here whether it is a shared one."""
    noted = tmp_path / "imports.jsonl"
    launcher = str(Path(__file__).with_name("_boot_watch_imports.py"))
    monkeypatch.setattr(
        test_real_boot, "ARBORA_ENTRY", (sys.executable, "-P", launcher)
    )
    page = _free_port()
    stack = _booted_stack(
        extra_config={
            "ENABLE_WEB_UI": "true",
            "WEBUI_ORIGIN": f"http://127.0.0.1:{page}",
            "ARBORA_WEBUI_PORT": str(page),
        },
        extra_env={"BOOT_IMPORTS": str(noted)},
    )

    def settled() -> bool:
        """The onboarding has begun, and nobody has loaded anything for a while."""
        quiet = time.time() - noted.stat().st_mtime > QUIET_S
        return quiet and "fleet-onboarding" in noted.read_text()

    with stack:
        _wait(settled, timeout=BOOT_TIMEOUT_S, what="the end of the imports")
        loads = [tuple(json.loads(line)) for line in noted.read_text().splitlines()]
    threads = {thread for _, thread, *_ in loads}
    assert {"MainThread", "fleet-onboarding", "CoService-overstory"} <= threads
    assert _shared(loads) == {}
