"""The secrets.sync run and key machines are described in the ontology (ARBORA-FLEET-R129.1)."""

from __future__ import annotations

import pytest

from arbora.api.ops import secrets_sync as m
from tests.ontology.machine_description import check_machine, load_store


def _edges(machine: str) -> set[tuple[str, str, str]]:
    return {(s, e, t.value) for (name, s, e), t in m.EDGES.items() if name == machine}


@pytest.mark.spec("ARBORA-FLEET-R129.1")
def test_classes_roll_up_to_the_core_classes() -> None:
    store = load_store()
    check_machine(
        store,
        name="SecretsSyncRun",
        states={s.value for s in m.RunState},
        terminal={s.value for s in m.RUN_TERMINALS},
        events={e.value for e in m.RunEvent},
        edges=_edges(m.RUN),
        guards={"SecretsSyncLeaseConsumed": "", "SecretsSyncNoKeyFailed": ""},
        initial=m.RunState.PREVIEWED.value,
    )
    check_machine(
        store,
        name="SecretsSyncKey",
        states={s.value for s in m.KeyState},
        terminal={s.value for s in m.KEY_TERMINALS},
        events={e.value for e in m.KeyEvent},
        edges=_edges(m.KEY),
        guards={"SecretsSyncValueSupplied": "", "SecretsSyncStillAbsent": ""},
        initial=m.KeyState.UNCHECKED.value,
    )


@pytest.mark.spec("ARBORA-FLEET-R129.1")
def test_the_guards_the_code_holds_are_the_guards_the_ontology_names() -> None:
    from tests.ontology.machine_description import _rows

    named = {g for guards in m.GUARDS.values() for g in guards}
    stored = {
        row[0]
        for row in _rows(
            load_store(),
            "SELECT ?f WHERE { ?g rdfs:subClassOf+ :TransitionGuard ; :storedForm ?f }",
        )
    }
    assert named <= stored
