"""The catalogue of the use cases and its judge, without a run (ARBORA-ACCEPTANCE-R007).

``USE_CASE_PACKS`` and ``USE_CASE_CATALOGUE`` name the packs and the catalogue.
"""

from __future__ import annotations

import os
from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest

from arbora.usecase.catalogue import UsecaseCase
from tests.scenarios import _use_case_sources as sources
from tests.scenarios._use_case_judge import Asked, Ran, judge, must_name
from tests.scenarios._use_case_orders import catalogue, changes_something, ordered
from tests.scenarios._use_case_parts import Part, missing_names
from tests.scenarios._use_case_systems import ANSWERS, Systems
from tests.scenarios._use_case_targets import needs

pytestmark = [
    pytest.mark.spec("ARBORA-ACCEPTANCE-R007"),
    pytest.mark.skipif(
        not {"USE_CASE_PACKS", "USE_CASE_CATALOGUE"} <= os.environ.keys(),
        reason="no use case was read: USE_CASE_PACKS and USE_CASE_CATALOGUE are not given",
    ),
]
_PACKS = Path(os.environ.get("USE_CASE_PACKS", "."))
_CASES = catalogue()
_EVERY_CASE = pytest.mark.parametrize("case", _CASES, ids=[case.id for case in _CASES])


@_EVERY_CASE
def test_the_catalogue_names_only_what_exists(case: UsecaseCase) -> None:
    assert missing_names(case, _PACKS) == []


class _Done:
    """A case whose calls came exactly as the steered model orders them."""

    def __init__(self, case: UsecaseCase, systems: Systems) -> None:
        self.case, self.systems = case, systems
        held = ordered([case], systems, _PACKS)
        self.orders = [order for part in held.values() for order in part]
        self.rows: list[dict[str, Any]] = []
        self.asked = Asked(states=["done"])
        for at, order in enumerate(self.orders, 1):
            self.add(order, float(at))

    def add(self, order: dict[str, Any], at: float) -> None:
        tool = order.get("tool") or order["op"]
        call = {"tool": tool, "server": order.get("server", "")}
        self.asked.calls.append({**call, "outcome": "ok", "at_ms": int(at * 1000)})
        if changes_something(tool):
            self.asked.approved.setdefault(tool, []).append(at - 0.5)
        if "server" in order:
            made = {"tool": tool, "at": at, "arguments": order["arguments"]}
            answer = ANSWERS[tool](self.systems, order["arguments"])
            self.rows.append({**made, "answer": answer})

    def failures(self) -> list[str]:
        values, wanted = (
            must_name(self.case.id, self.systems),
            needs(self.case.id, self.systems),
        )
        self.asked.answers = [" ".join(values)]
        part = Part(self.case, None, self.case.steps)
        told = sources.held(self.systems) if self.case.id == sources.CASE else ""
        ran = Ran(self.case, [(part, self.asked)], wanted, values, told)
        return judge([ran], self.rows, changes_something)[self.case.id].failures


@_EVERY_CASE
def test_the_judge_accepts_only_the_calls_of_the_case(case: UsecaseCase) -> None:
    done = _Done(case, Systems("one"))
    assert done.failures() == []
    for number, row in enumerate(done.rows):
        lacks = deepcopy(done)
        del lacks.rows[number]
        assert lacks.failures(), row
    for order in done.orders:
        if changes_something(order.get("tool") or order["op"]):
            twice = deepcopy(done)
            twice.add(order, 99.0)
            assert twice.failures(), order
    beside = deepcopy(done)
    other = {"server": "x", "tool": "sm_service_restart_service"}
    beside.add({**other, "arguments": {"service_name": "database"}}, 99.0)
    assert beside.failures()
