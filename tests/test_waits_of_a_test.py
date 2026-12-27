"""A named wait ends before the limit that would kill the process (ARBORA-DEPLOY-R004.1)."""

from __future__ import annotations

import time

import pytest

from tests._test_time import LAST_WORDS_S, limit_of, within
from tests.test_real_boot import HEAVY_BOOT_TEST_TIMEOUT_S, _wait

pytestmark = pytest.mark.spec("ARBORA-DEPLOY-R004.1")


@pytest.mark.timeout(LAST_WORDS_S + 2)
def test_a_wait_longer_than_its_test_says_what_did_not_come() -> None:
    begun = time.monotonic()
    with pytest.raises(AssertionError, match="timed out waiting for the statement"):
        _wait(lambda: False, timeout=300, what="the statement")
    assert time.monotonic() - begun < 5


def test_a_short_wait_stays_short() -> None:
    assert within(3) == 3


def test_every_real_boot_has_the_time_of_a_boot(request: pytest.FixtureRequest) -> None:
    """Also when its module names no limit, which would be the suite's own short one."""
    from tests.conftest import _give_a_boot_its_time

    item = request.node
    item.add_marker(pytest.mark.real_boot)
    _give_a_boot_its_time(item)
    assert limit_of(item) == HEAVY_BOOT_TEST_TIMEOUT_S
