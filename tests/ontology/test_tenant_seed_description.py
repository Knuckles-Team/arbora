"""The tenant seed machine is described in the ontology (ARBORA-OPS-R992.2)."""

from __future__ import annotations

import pytest

from arbora.api.invoke.approval_rules import SEED_EDGES, SeedEvent, SeedState

from tests.ontology.machine_description import check_machine, load_store


@pytest.mark.spec("ARBORA-OPS-R992.2")
def test_classes_roll_up_to_the_core_classes() -> None:
    check_machine(
        load_store(),
        name="TenantSeed",
        states={s.value for s in SeedState},
        terminal=set(),
        events={e.value for e in SeedEvent},
        edges={(s.value, e.value, t.value) for (s, e), t in SEED_EDGES.items()},
        guards=None,
        initial="NotAttempted",
    )
