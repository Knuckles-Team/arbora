"""The list-changed delivery machine is described in the ontology (ARBORA-FLEET-R102.1)."""

from __future__ import annotations

import pytest

from arbora.fleet.session_notifications import (
    EDGES,
    INITIAL,
    ChangeDeliveryEvent,
    ChangeDeliveryState,
)
from tests.ontology.machine_description import check_machine, load_store


@pytest.mark.spec("ARBORA-FLEET-R102.1")
def test_classes_roll_up_to_the_core_classes() -> None:
    check_machine(
        load_store(),
        name="ChangeDelivery",
        states={s.value for s in ChangeDeliveryState},
        terminal=set(),
        events={e.value for e in ChangeDeliveryEvent},
        edges={(s.value, e.value, t.value) for (s, e), t in EDGES.items()},
        guards={"GenerationAcknowledged": "generation_acknowledged"},
        initial=INITIAL.value,
    )
