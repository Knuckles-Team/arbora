"""The order outlet machine is described in the ontology (ARBORA-DATA-MARKET-R007.9)."""

from __future__ import annotations

import pytest

from arbora.api.domain.finance import order_outlet as m
from tests.ontology.machine_description import check_machine, load_store


@pytest.mark.spec("ARBORA-DATA-MARKET-R007.9")
def test_classes_roll_up_to_the_core_classes() -> None:
    check_machine(
        load_store(),
        name="OrderOutlet",
        states={s.value for s in m.OutletState},
        terminal=set(),
        events={e.value for e in m.OutletEvent},
        edges={(s.value, e.value, t.value) for (s, e), t in m.OUTLET_EDGES.items()},
        guards={"OrderOutletModeIsPaper": "", "OrderOutletConfirmed": ""},
        initial=m.OutletState.CLOSED.value,
    )
