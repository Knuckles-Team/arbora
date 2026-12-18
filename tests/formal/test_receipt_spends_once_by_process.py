"""Theorem approvals/receipt_spends_once_by_process against the current model (ARBORA-OPS-R993)."""

from __future__ import annotations

import itertools

import pytest

from arbora.api.ops.approval_receipts import (
    ReceiptEvent,
    ReceiptState,
    ReceiptTransitionIllegal,
    transition,
)

pytestmark = pytest.mark.spec("ARBORA-OPS-R993")


def test_the_theorem_checks_against_the_current_model() -> None:
    """Every event sequence of length up to six spends at most once."""
    for length in range(1, 7):
        for events in itertools.product(ReceiptEvent, repeat=length):
            state: ReceiptState | None = None
            spends = 0
            for event in events:
                try:
                    state = transition(state, event)
                except ReceiptTransitionIllegal:
                    continue
                spends += event is ReceiptEvent.SPEND
            assert spends <= 1, events
    # A spend succeeds only on a receipt an issue created.
    with pytest.raises(ReceiptTransitionIllegal):
        transition(None, ReceiptEvent.SPEND)
