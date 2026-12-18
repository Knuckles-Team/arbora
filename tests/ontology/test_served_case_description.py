"""The served use case machine is described in the ontology (ARBORA-FLEET-R127.1)."""

from __future__ import annotations

import pytest

from arbora.usecase.prompts import (
    EDGES,
    INITIAL,
    ServedCaseEvent,
    ServedCaseState,
)
from tests.ontology.machine_description import check_machine, load_store


@pytest.mark.spec("ARBORA-FLEET-R127.1")
def test_classes_roll_up_to_the_core_classes() -> None:
    check_machine(
        load_store(),
        name="ServedCase",
        states={s.value for s in ServedCaseState},
        terminal=set(),
        events={e.value for e in ServedCaseEvent},
        edges={(s.value, e.value, t.value) for (s, e, _g), t in EDGES.items()},
        guards={"CaseServable": "servable", "CaseNotServable": "not_servable"},
        initial=INITIAL.value,
    )
