"""The approval rule machine is described in the ontology (ARBORA-OPS-R992)."""

from __future__ import annotations

import pytest

from arbora.api.invoke.approval_rules import RULE_EDGES, RuleEvent, RuleState

from tests.ontology.machine_description import check_machine, load_store


@pytest.mark.spec("ARBORA-OPS-R992")
def test_classes_roll_up_to_the_core_classes() -> None:
    check_machine(
        load_store(),
        name="ApprovalRule",
        states={s.value for s in RuleState},
        terminal=set(),
        events={e.value for e in RuleEvent},
        edges={(s.value, e.value, t.value) for (s, e), t in RULE_EDGES.items()},
        guards={"OperatorRoleHeld": "", "WeakeningApproved": ""},
        initial="Unseeded",
    )
