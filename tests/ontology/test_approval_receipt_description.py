"""The approval receipt machine is described in the ontology (ARBORA-OPS-R993)."""

from __future__ import annotations

import pytest

from arbora.api.ops.approval_receipts import RECEIPT_EDGES, TERMINALS, ReceiptEvent, ReceiptState

from tests.ontology.machine_description import check_machine, load_store


@pytest.mark.spec("ARBORA-OPS-R993")
def test_classes_roll_up_to_the_core_classes() -> None:
    check_machine(
        load_store(),
        name="ApprovalReceipt",
        states={s.value for s in ReceiptState} | {"absent"},
        terminal={s.value for s in TERMINALS},
        events={e.value for e in ReceiptEvent},
        edges={(s.value if s else "absent", e.value, t.value) for (s, e), t in RECEIPT_EDGES.items()},
        guards={"ApprovedItemHeld": "", "BindingDigestMatches": ""},
        initial="absent",
    )
