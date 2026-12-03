"""The sandbox run machine is described in the ontology (ARBORA-DEPLOY-R019.6)."""

from __future__ import annotations

import pytest

from arbora.deployment.sandbox_run import EDGES, SandboxEvent, SandboxState
from tests.ontology.machine_description import check_machine, load_store


@pytest.mark.spec("ARBORA-DEPLOY-R019.6")
def test_classes_roll_up_to_the_core_classes() -> None:
    check_machine(
        load_store(),
        name="SandboxRun",
        machine_name="SandboxRunMachine",
        states={s.value for s in SandboxState},
        terminal=set(),
        events={e.value for e in SandboxEvent},
        edges={(s.value, e.value, t.value) for (s, e), t in EDGES.items()},
        initial=SandboxState.IDLE.value,
    )
