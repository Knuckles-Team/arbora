"""The built-in agent entry machine is described in the ontology (ARBORA-BUILTIN-R017.1)."""

from __future__ import annotations

import pytest

from arbora.api.domain.agent_host.builtin_agent import (
    EDGES,
    INITIAL,
    BuiltinEntryEvent,
    BuiltinEntryState,
)
from tests.ontology.machine_description import check_machine, load_store


@pytest.mark.spec("ARBORA-BUILTIN-R017.1")
def test_classes_roll_up_to_the_core_classes() -> None:
    check_machine(
        load_store(),
        name="BuiltinEntry",
        states={s.value for s in BuiltinEntryState},
        terminal=set(),
        events={e.value for e in BuiltinEntryEvent},
        edges={(s.value, e.value, t.value) for (s, e), t in EDGES.items()},
        guards={"BuiltinEntryRegistrarOwns": "registrar_owns"},
        initial=INITIAL.value,
    )
