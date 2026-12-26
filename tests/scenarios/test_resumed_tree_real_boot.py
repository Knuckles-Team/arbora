"""What a tree may do that its person resumes after a restart (ARBORA-CAPACITY-R756.2).

It goes on with the rights that it was started with, although its person has more by then.
Everything is the served one but the model. That no switch approves its calls is proven in
``tests/test_real_boot_resumed_run.py``.
"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

import pytest

from arbora.usecase.catalogue import UsecaseCase
from tests import test_real_boot as real_boot
from tests.access.test_approval_decision_real_engine import AGENT
from tests.scenarios import test_agent_graph_real_boot as tree
from tests.scenarios import test_template_start_real_boot as template
from tests.scenarios import test_use_cases as cases
from tests.scenarios._use_case_named import bundled

pytestmark = [*tree.pytestmark, pytest.mark.spec("ARBORA-CAPACITY-R756.2")]

_LOOK = tree._step("services", tree._KUMA, "uptime_kuma_get_monitors")
_LISTS = tree._step("lists", tree._MAIL, "listmonk_get_lists", "services")
_CASE = UsecaseCase.model_validate(
    {
        "id": "two-reads",
        "question": "How is it?",
        "availability": "works_today",
        "agents": [tree._KUMA, tree._MAIL],
        "connectors": [
            {"id": "uptime-kuma-agent", "min_version": "0"},
            {"id": "listmonk-api", "min_version": "0"},
        ],
        "steps": [_LOOK, _LISTS],
    }
)


class _Model(tree._Model):
    """Holds the second step."""

    steps = {step.label: step for step in _CASE.steps}
    held = frozenset({"Do lists"})


def _wait(person: Any, true: Any, what: str, seconds: float) -> None:
    def shown() -> str:
        return f"{dict(_Model.asked)} {tree._running(person)}"

    real_boot._wait(true, timeout=seconds, what=what, logs=shown)


def _door(stack: Any, *without: str) -> Any:
    """The one person, with a token that leaves out the rights ``without``."""
    roles = tuple(sorted({*cases._RIGHTS} - {*without}))
    session = uuid.uuid4().hex
    return cases._Rpc(
        stack, lambda: stack["mint"](AGENT, roles=roles, session_ref=session)
    )


def test_a_tree_that_is_resumed_after_a_restart_keeps_the_rights_of_its_start(
    tmp_path: Path,
) -> None:
    def model(port: int, _orders: Path) -> Any:
        return tree._gated(port, model=_Model)

    _Model.asked.clear()
    _Model.may_go_on.clear()
    with (
        bundled([_CASE]),
        template._served(tmp_path, model) as (person, fleet, stack),
    ):
        # Without the right to use connectors no step can call one.
        person.asks = _door(stack, "mcp:delegate")
        task = dict(person.start_named(_CASE, "Please.", ""))
        _wait(person, lambda: _Model.asked["Do lists"], "the second step", 120)
        run = {"run_id": person.state(task["id"], [])["run_id"]}
        person._keyed(person.asks, "agents.tasks.pause", run)
        _Model.may_go_on.set()
        stack["restart_arbora"](real_boot._kill)
        cases._until_read(stack, template._NAMES)

        person.asks = _door(stack)
        person._keyed(person.asks, "agents.tasks.resume", run)

        # The step waits until the hold of the dead process has passed: two minutes.
        def ended() -> bool:
            return tree._state(person, task) in cases._ENDED

        _wait(person, ended, "the end", 240)
        assert _Model.asked["Do services"] == 1 and _Model.asked["Do lists"] >= 1
        assert not fleet.calls() and not person.waiting()
