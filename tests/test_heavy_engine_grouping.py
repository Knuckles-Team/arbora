"""Full-stack engine modules share one xdist worker, so none waits on the slot."""

from __future__ import annotations

import types

import pytest

from tests.conftest import HEAVY_ENGINE_GROUP, boots_a_full_stack


@pytest.mark.spec("ARBORA-RELEASE-R001.4")
def test_a_module_with_its_own_boot_or_the_shared_stack_is_grouped() -> None:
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
            "xdist_group",
        ],
        capture_output=True,
        text=True,
        check=False,
        cwd=str(pytestconfig.rootpath),
    )
    assert HEAVY_ENGINE_GROUP and "test_real_boot.py" in out.stdout, out.stdout[-400:]
