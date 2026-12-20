"""The capacity admission machine is described in the ontology (ARBORA-CAPACITY-R750.757)."""

from __future__ import annotations

import pytest

from arbora.fleet.scaling.admission import (
    EDGES,
    INITIAL,
    TERMINALS,
    CapacityEvent,
    CapacityState,
)
from tests.ontology.machine_description import check_machine, load_store


@pytest.mark.spec("ARBORA-CAPACITY-R750.757")
def test_classes_roll_up_to_the_core_classes() -> None:
    check_machine(
        load_store(),
        name="CapacityAdmission",
        states={s.value for s in CapacityState},
        terminal={s.value for s in TERMINALS},
        events={e.value for e in CapacityEvent},
        edges={(s.value, e.value, t.value) for (s, e), t in EDGES.items()},
        guards={"WithinEndpointLimit": "within_endpoint_limit"},
        initial=INITIAL.value,
    )
