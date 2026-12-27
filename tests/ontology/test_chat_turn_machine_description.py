"""The machine of a chat message is described in the ontology (ARBORA-MESSAGING-R007.4)."""

from __future__ import annotations

import pytest

from arbora.messaging.chat_turns import TURN_EDGES, TurnEvent, TurnState
from tests.ontology.machine_description import check_machine, load_store


@pytest.mark.spec("ARBORA-MESSAGING-R007.4")
def test_the_pack_describes_every_move_of_a_chat_message() -> None:
    check_machine(
        load_store(),
        name="ChatTurn",
        states={state.value for state in TurnState},
        terminal={TurnState.DONE.value},
        events={event.value for event in TurnEvent},
        edges={
            (state.value, event.value, after.value)
            for (state, event), after in TURN_EDGES.items()
        },
        initial=TurnState.STORED.value,
    )
