"""The channel-ticket state machine, one test per transition (ARBORA-OPS-R946.2)."""

from __future__ import annotations

import pytest

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops.workspace_channels import (
    TICKET_EDGES,
    Ticket,
    TicketEvent,
    TicketState,
    ticket_transition,
)

pytestmark = pytest.mark.spec("ARBORA-OPS-R946.2")
S, E = TicketState, TicketEvent
BOUND = {"principal": "p", "workspace_id": "w", "kind": "terminal", "now": 1.0}


def _ticket(state: TicketState) -> Ticket:
    return Ticket("c" * 16, "p", "t", "w", "terminal", "s", 30.0, state)


@pytest.mark.parametrize(
    ("state", "event", "target"), [(s, e, t) for (s, e), t in TICKET_EDGES.items()]
)
def test_every_legal_edge_moves_the_ticket(
    state: TicketState, event: TicketEvent, target: TicketState
) -> None:
    moved = ticket_transition(_ticket(state), event, **BOUND)
    assert moved.state is target and moved.channel_id == _ticket(state).channel_id


def test_the_machine_has_exactly_the_documented_edges() -> None:
    assert set(TICKET_EDGES) == {
        (S.ISSUED, E.REDEEM),
        (S.ISSUED, E.EXPIRE),
        (S.ISSUED, E.CLOSE),
        (S.ISSUED, E.REVOKE),
        (S.ACTIVE, E.CLOSE),
        (S.ACTIVE, E.REVOKE),
    }


@pytest.mark.parametrize(
    ("state", "event"),
    [(s, e) for s in S for e in E if (s, e) not in TICKET_EDGES],
)
def test_every_other_pair_refuses_channel_state_illegal(
    state: TicketState, event: TicketEvent
) -> None:
    with pytest.raises(OperationRefused) as refused:
        ticket_transition(_ticket(state), event, **BOUND)
    assert refused.value.code == "CHANNEL_STATE_ILLEGAL"


@pytest.mark.parametrize(
    "override",
    [
        {"principal": "other"},
        {"workspace_id": "other"},
        {"kind": "lsp"},
        {"now": 30.0},
        {"now": 99.0},
    ],
)
def test_a_failed_redeem_guard_refuses_with_the_same_code_as_a_used_ticket(
    override: dict[str, object],
) -> None:
    with pytest.raises(OperationRefused) as refused:
        ticket_transition(_ticket(S.ISSUED), E.REDEEM, **{**BOUND, **override})
    assert refused.value.code == "CHANNEL_STATE_ILLEGAL"
