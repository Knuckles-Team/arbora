"""The arbora-city run machine is described in the ontology (ARBORA-DEPLOY-R019.12)."""

from __future__ import annotations

import pytest

from arbora.deployment.arbora_city_run import (
    EDGES,
    INITIAL,
    ArboraCityEvent,
    ArboraCityState,
)
from tests.ontology.machine_description import check_machine, load_store


@pytest.mark.spec("ARBORA-DEPLOY-R019.12")
def test_classes_roll_up_to_the_core_classes() -> None:
    check_machine(
        load_store(),
        name="ArboraCityRun",
        states={s.value for s in ArboraCityState},
        terminal=set(),
        events={e.value for e in ArboraCityEvent},
        edges={(s.value, e.value, t.value) for (s, e), t in EDGES.items()},
        initial=INITIAL.value,
    )
