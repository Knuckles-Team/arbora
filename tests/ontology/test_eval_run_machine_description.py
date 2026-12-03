"""The eval run machine is described in the ontology (ARBORA-FLEET-R094.5)."""

from __future__ import annotations

import pytest

from arbora.evals.run_machine import RUN_EDGES, RunEvent, RunState
from tests.ontology.machine_description import check_machine, load_store


@pytest.mark.spec("ARBORA-FLEET-R094.5")
def test_classes_roll_up_to_the_core_classes() -> None:
    check_machine(
        load_store(),
        name="EvalRun",
        machine_name="EvalRunMachine",
        states={s.value for s in RunState},
        terminal={RunState.SCORED.value, RunState.FAILED.value},
        events={e.value for e in RunEvent},
        edges={(s.value, e.value, t.value) for (s, e), t in RUN_EDGES.items()},
        initial=RunState.QUEUED.value,
    )
