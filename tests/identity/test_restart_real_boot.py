"""What a restart does to the runs of people, on a real engine (ARBORA-A2A-R001.2.2.4)."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest

from arbora.work_items import RUN_HOLD_SECONDS
from tests._boot_model import REPLY
from tests.identity.test_provider_sign_in_real_boot import _ask, call, enter
from tests.identity.test_sessions_end_real_boot import (
    TASK_PLAN,
    _confirmed,
    _ended,
    _is_up,
    _principal_of,
    _set_up,
    _slow,
    _working,
)
from tests.test_real_boot import HEAVY_BOOT_TEST_TIMEOUT_S, _wait

pytestmark = [
    pytest.mark.real_boot,
    pytest.mark.timeout(HEAVY_BOOT_TEST_TIMEOUT_S),
    pytest.mark.spec("ARBORA-A2A-R001.2.2.4"),
]


def _kill(process: Any) -> None:
    process.kill()
    process.wait(30)


# spec: ARBORA-A2A-R001.2.2.4
@pytest.mark.parametrize("settings", [{}, TASK_PLAN], ids=["plain", "stored-plan"])
def test_a_run_ends_when_arbora_dies_and_its_person_reads_why(
    settings: dict[str, str],
) -> None:
    """The run of a person whose sessions were all ended names that reason instead."""
    with _set_up(**settings) as (stack, _env, provider, browser):
        people = {name: enter(provider, browser, name) for name in ("ada", "bob")}
        who = call(people["ada"], "identity.self.get", {})[1]["result"]["value"]
        with ThreadPoolExecutor(2) as other:
            for person in people.values():
                other.submit(_ask, person, _slow())
            tasks = {name: _working(stack, p) for name, p in people.items()}
            stack["restart_arbora"](_kill)
        _wait(
            lambda: _is_up(people["bob"]),
            timeout=120,
            what="the restart",
            logs=stack["logs"],
        )
        root = provider._token("root", {"groups": ["it"]})
        done = _confirmed(
            stack,
            root,
            "identity.users.force_logout",
            {"user_id": _principal_of(who)},
        )
        assert done.status_code == 200, done.text
        limit = RUN_HOLD_SECONDS + 60
        assert _ended(stack, people["bob"], tasks["bob"], within=limit) == (
            "failed RUN_INTERRUPTED"
        )
        people["ada"] = enter(provider, browser, "ada")
        assert _ended(stack, people["ada"], tasks["ada"], within=limit) == (
            "failed SESSIONS_ENDED"
        )
        # Nothing of the old run stands in the way of a new one.
        status, text = _ask(people["bob"], "hello again")
        assert (status, REPLY in text) == (200, True), text[-3000:]
