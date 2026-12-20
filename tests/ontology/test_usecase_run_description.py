"""The use-case run machine is described in the ontology (ARBORA-FLEET-R100.1)."""

from __future__ import annotations

import pytest

from arbora.usecase.runs import (
    EDGES,
    INITIAL,
    TERMINALS,
    UsecaseRunEvent,
    UsecaseRunState,
)
from tests.ontology.machine_description import check_machine, load_store


@pytest.mark.spec("ARBORA-FLEET-R100.1")
def test_classes_roll_up_to_the_core_classes() -> None:
    check_machine(
        load_store(),
        name="UsecaseRun",
        states={s.value for s in UsecaseRunState},
        terminal={s.value for s in TERMINALS},
        events={e.value for e in UsecaseRunEvent},
        edges={(s.value, e.value, t.value) for (s, e), t in EDGES.items()},
        guards={"LastPhase": "last_phase", "ActsDone": "acts_done"},
        initial=INITIAL.value,
    )
