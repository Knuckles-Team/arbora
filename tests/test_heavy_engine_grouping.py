"""Full-stack engine modules carry the heavy_engine marker and run serially."""

from __future__ import annotations

import types

import pytest

from tests.conftest import HEAVY_ENGINE_GROUP, boots_a_full_stack


@pytest.mark.spec("ARBORA-RELEASE-R001.4", "ARBORA-RELEASE-R001.5")
def test_a_module_with_its_own_boot_or_the_shared_stack_is_marked_heavy() -> None:
    from tests import test_real_boot

    own = {"_booted_stack": object()}
    shared = {"stack": test_real_boot.stack}
    assert boots_a_full_stack(own) and boots_a_full_stack(shared)


@pytest.mark.spec("ARBORA-RELEASE-R001.4")
def test_an_ordinary_module_stays_distributed() -> None:
    other = types.SimpleNamespace(__module__="tests.api.test_other")
    assert not boots_a_full_stack({"stack": other, "helper": object()})
    assert not boots_a_full_stack({})


@pytest.mark.spec("ARBORA-RELEASE-R001.4")
def test_the_real_boot_modules_collect_into_the_one_group(
    pytestconfig: pytest.Config,
) -> None:
    import subprocess
    import sys

    out = subprocess.run(  # nosec B603 - fixed argv
        [
            sys.executable,
            "-m",
            "pytest",
            "--collect-only",
            "-q",
            "-p",
            "no:cacheprovider",
            "tests/test_real_boot.py",
            "tests/api/test_schedule_served.py",
            "-m",
            "heavy_engine",
        ],
        capture_output=True,
        text=True,
        check=False,
        cwd=str(pytestconfig.rootpath),
    )
    assert HEAVY_ENGINE_GROUP and "test_real_boot.py" in out.stdout, out.stdout[-400:]


@pytest.mark.spec("ARBORA-RELEASE-R001.4")
def test_a_boot_without_a_limit_gets_the_one_of_a_boot() -> None:
    from tests.conftest import _give_a_boot_its_time
    from tests.test_real_boot import HEAVY_BOOT_TEST_TIMEOUT_S

    class Item:
        def __init__(self, *marks: pytest.MarkDecorator) -> None:
            self.marks = [mark.mark for mark in marks]

        def get_closest_marker(self, name: str) -> pytest.Mark | None:
            return next((mark for mark in self.marks if mark.name == name), None)

        def add_marker(self, mark: pytest.MarkDecorator) -> None:
            self.marks.append(mark.mark)

    def limit(*marks: pytest.MarkDecorator) -> object:
        item = Item(*marks)
        _give_a_boot_its_time(item)  # type: ignore[arg-type]
        found = item.get_closest_marker("timeout")
        return found and found.args

    boot = pytest.mark.real_boot
    assert limit(boot) == (HEAVY_BOOT_TEST_TIMEOUT_S,)
    assert limit(boot, pytest.mark.timeout(7)) == (7,)
    assert limit() is None
