"""A team of agents works longer than the sign-in that started it (ARBORA-A2A-R001.2.2.1).

Five agents over three levels on a real engine. The sign-in lives for seconds, and the
second level waits at the model until it is long over.
"""

from __future__ import annotations

import asyncio
import collections
import json
import time
from pathlib import Path
from typing import Any

import pytest

from tests.access.test_approval_decision_real_engine import AGENT
from tests.scenarios import test_agent_graph_real_boot as graph
from tests.scenarios import test_template_start_real_boot as template
from tests.scenarios import test_use_cases as cases
from tests.scenarios._use_case_named import bundled
from tests.test_real_boot import _linked_person
from tests.test_real_boot_run_delegation import _status

pytestmark = [*graph.pytestmark, pytest.mark.spec("ARBORA-A2A-R001.2.2.1")]
TOKEN_S = 20


class _Person:
    """Somebody whose sign-in the test makes short, and renews only when it looks."""

    def __init__(self, person: Any, stack: Any) -> None:
        self.person, self._stack, self.seconds = person, stack, 300
        person.asks = cases._Rpc(stack, self._token)

    def _token(self) -> str:
        rights = tuple(sorted(cases._RIGHTS))
        return str(self._stack["mint"](AGENT, roles=rights, ttl=self.seconds))


def _begun_with_a_short_sign_in(who: _Person) -> tuple[dict[str, Any], float]:
    """The tree, and when the sign-in that started it is over."""
    graph._Model.asked.clear()
    graph._Model.may_go_on.clear()
    who.seconds = TOKEN_S
    task = who.person.start_named(graph._CASE, "Please look.", "")
    over = time.monotonic() + TOKEN_S
    who.seconds = 300
    graph._until(
        who.person,
        lambda: graph._SECOND <= set(graph._Model.asked),
        "the second level",
    )
    return dict(task), over


def _children(person: Any, task: dict[str, Any]) -> dict[str, str]:
    """The working agents below the first one, each by its run."""
    lead = person.state(task["id"], [])["run_id"]
    rows = graph._running(person)
    return {run: row["agent_id"] for run, row in rows.items() if run != lead}


def test_every_agent_works_on_after_the_sign_in_that_started_the_team(
    tmp_path: Path,
) -> None:
    with (
        bundled([graph._CASE]),
        template._served(tmp_path, graph._gated) as (person, fleet, stack),
    ):
        who = _Person(person, stack)
        task, over = _begun_with_a_short_sign_in(who)
        time.sleep(max(0.0, over - time.monotonic()) + 15)
        graph._Model.may_go_on.set()
        graph._until(
            person, lambda: graph._state(person, task) in cases._ENDED, "the end", 90
        )
        assert graph._state(person, task) == "done", person.answer_of(task["id"])
        called = collections.Counter(call["tool"] for call in fleet.calls())
        steps = collections.Counter(step.tool for step in graph._CASE.steps)
        assert called == steps


def test_a_person_who_is_disabled_ends_every_agent_of_the_team(tmp_path: Path) -> None:
    with (
        bundled([graph._CASE]),
        template._served(tmp_path, graph._gated) as (person, fleet, stack),
    ):
        who = _Person(person, stack)
        task, _over = _begun_with_a_short_sign_in(who)
        below = _children(person, task)
        assert len(below) == 2, below
        before, account = len(fleet.calls()), asyncio.run(_linked_person(stack, AGENT))
        asyncio.run(_status(stack, account, "disabled"))
        try:
            graph._Model.may_go_on.set()
            # Nobody of the team calls a system or asks the model again.
            time.sleep(25)
        finally:
            asyncio.run(_status(stack, account, "active"))
        time.sleep(32)  # A disabling refuses the sign-ins of its next seconds.
        assert not graph._running(person)
        ended = person.state(task["id"], [])
        assert (ended["state"], ended["error_code"]) == ("failed", "PERSON_DISABLED"), (
            json.dumps(ended)
        )
        ends = {run: person.child(run) for run in below}
        codes = {run: (row or {}).get("error_code") for run, row in ends.items()}
        assert set(codes.values()) == {"PERSON_DISABLED"}, json.dumps(ends)
        assert len(fleet.calls()) == before
        assert graph._Model.asked["Do campaigns"] == 0
