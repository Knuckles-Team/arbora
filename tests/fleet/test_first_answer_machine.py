"""Every move and every refusal of a server's first answer (ARBORA-FLEET-R101.30.1)."""

from __future__ import annotations

import asyncio
import itertools
import threading

import pytest

from arbora.fleet.first_answer_machine import (
    ANSWER_EDGES,
    INITIAL,
    TERMINALS,
    AnswerEvent,
    AnswerState,
    AnswerTransitionRefused,
    FirstAnswers,
    transition,
)

pytestmark = pytest.mark.spec("ARBORA-FLEET-R101.30.1")
S, E = AnswerState, AnswerEvent

MOVES = {
    (S.ASKING, E.ANSWER): S.ANSWERED,
    (S.ASKING, E.NO_ANSWER): S.SILENT,
    (S.ASKING, E.STOP): S.STOPPED,
    (S.SILENT, E.ANSWER): S.ANSWERED,
    (S.SILENT, E.LEAVE): S.GONE,
    (S.SILENT, E.STOP): S.STOPPED,
    (S.GONE, E.RETURN): S.SILENT,
    (S.GONE, E.STOP): S.STOPPED,
}


@pytest.mark.parametrize(("state", "event"), list(itertools.product(S, E)))
def test_every_pair_moves_or_is_refused(state: AnswerState, event: AnswerEvent) -> None:
    if (state, event) in MOVES:
        assert transition(state, event) is MOVES[state, event]
        return
    with pytest.raises(AnswerTransitionRefused) as refused:
        transition(state, event)
    assert (refused.value.from_state, refused.value.event) == (state, event)
    assert refused.value.code == "ANSWER_TRANSITION_ILLEGAL"


def test_a_silent_server_has_a_way_out_and_a_terminal_state_has_none() -> None:
    assert {INITIAL, *ANSWER_EDGES.values()} == set(S)
    assert not [edge for edge in ANSWER_EDGES if edge[0] in TERMINALS]
    assert {e for state, e in ANSWER_EDGES if state is S.SILENT} == {
        E.ANSWER,
        E.LEAVE,
        E.STOP,
    }


async def test_the_waiters_hear_the_first_and_the_late_answer() -> None:
    answers, late = FirstAnswers(), []
    answers.late_answer = lambda: late.append(1)
    first = asyncio.create_task(answers.first("one"))
    await asyncio.sleep(0)
    answers.expect(["one", "two"])
    answers.fire("two", E.ANSWER)
    assert await answers.first("two") and await answers.later("two")
    assert not late, "it answered at first"
    answers.fire("one", E.NO_ANSWER)
    assert not await first
    later = asyncio.create_task(answers.later("one"))
    await asyncio.sleep(0)
    answering = threading.Thread(target=answers.fire, args=("one", E.ANSWER))
    answering.start()
    assert await asyncio.wait_for(later, 5)
    await asyncio.to_thread(answering.join, 5)  # it tells the waiters first
    assert late == [1] and await answers.first("one")


async def test_a_server_that_is_no_longer_served_holds_nobody_up() -> None:
    answers = FirstAnswers()
    answers.expect(["one"])
    assert await answers.first("other") and not await answers.later("other")
    assert answers.state("other") is None
    answers.fire("one", E.NO_ANSWER)
    answers.fire("one", E.LEAVE)
    assert await answers.first("one") and not await answers.later("one")


@pytest.mark.parametrize("listed", [True, False])
async def test_a_stop_releases_everybody(listed: bool) -> None:
    answers = FirstAnswers()
    if listed:
        answers.expect(["one", "two"])
        answers.fire("two", E.ANSWER)
    waits = asyncio.create_task(answers.later("one"))
    await asyncio.sleep(0)
    answers.stop()
    assert not await asyncio.wait_for(waits, 5)
    assert answers.state("two") is (S.ANSWERED if listed else None)
