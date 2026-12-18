"""The approval item machine is described in the ontology (ARBORA-OPS-R993.1)."""

from __future__ import annotations

import pytest

from arbora.api.ops.approvals import APPROVAL_EDGES, TERMINALS, ApprovalEvent, ApprovalState

from tests.ontology.machine_description import check_machine, load_store


@pytest.mark.spec("ARBORA-OPS-R993.1")
def test_classes_roll_up_to_the_core_classes() -> None:
    check_machine(
        load_store(),
        name="ApprovalItem",
        states={s.value for s in ApprovalState},
        terminal={s.value for s in TERMINALS},
        events={e.value for e in ApprovalEvent},
        edges={(s.value, e.value, t.value) for (s, e), t in APPROVAL_EDGES.items()},
        guards={"ApproverNotProposer": "", "BeforeDeadline": ""},
        initial="pending",
    )
