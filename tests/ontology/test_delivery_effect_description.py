"""The machine of a delivery write is described in the ontology (ARBORA-OPS-R896.12)."""

from __future__ import annotations

import pytest

from arbora.api.ops.delivery_effect_state import (
    EDGES,
    INITIAL,
    TERMINALS,
    DeliveryEvent,
    DeliveryState,
)
from tests.ontology.machine_description import check_machine, load_store


@pytest.mark.spec("ARBORA-OPS-R896.12")
def test_the_description_equals_the_edge_table() -> None:
    check_machine(
        load_store(),
        name="DeliveryEffect",
        states={state.value for state in DeliveryState},
        terminal={state.value for state in TERMINALS},
        events={event.value for event in DeliveryEvent},
        edges={(f.value, e.value, t.value) for (f, e), t in EDGES.items()},
        initial=INITIAL.value,
    )
