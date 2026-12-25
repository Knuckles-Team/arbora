"""Two calls at one account at once, in every order of their requests (IDENTITY-R062)."""

from __future__ import annotations

import itertools
from collections.abc import Callable, Sequence

import pytest

from arbora.identity.disabling import _OVER_MS, Standing
from arbora.identity.engine_admin import IdentityRefused

from ._two_calls import WORDS, Caller, Running, World, alone, orders, overlapping
from ._two_calls import by_hand as by_hand

pytestmark = pytest.mark.spec("ARBORA-IDENTITY-R062")
_Make = Callable[[], World]
_BEFORE: list[tuple[str, ...]] = [
    (),
    ("arbora off",),
    ("directory off",),
    ("arbora off", "directory off"),
    ("arbora off", "past arbora on"),
]
_TAKES_OUT = {"arbora off", "arbora gone"}
_KEEPS_IN = {"arbora on", "both on", "directory on"}
_PAIRS = [*itertools.product(WORDS, repeat=2)]
#: No call alone needs more requests than this.
_STEPS = 6


def _start(make: _Make, before: Sequence[str]) -> World:
    world = make()
    for word in before:
        if word == "past arbora on":
            world.status = "active"
        else:
            assert alone(world, word).is_true
    return world


def _one_after_the_other(make: _Make, before: Sequence[str], words: Sequence[str]):
    """The states that the two calls can lead to when they do not overlap."""
    found = set()
    for order in (words, words[::-1]):
        world = _start(make, before)
        for word in order:
            alone(world, word)
        found.add((world.status, world.marks.state))
    return found


@pytest.mark.parametrize("before", _BEFORE, ids=" and ".join)
@pytest.mark.parametrize("words", _PAIRS, ids=" and ".join)
def test_two_calls_end_as_if_one_had_waited(
    by_hand: _Make, words: list[str], before: Sequence[str]
) -> None:
    wanted = _one_after_the_other(by_hand, before, words)
    for order in orders(_STEPS, 3):
        world = _start(by_hand, before)
        calls = [Running(world, word) for word in words]
        overlapping(calls, order)
        where = (order, [call.answer for call in calls])
        assert world.is_true and not world.marks.under_way, where
        assert (world.status, world.marks.state) in wanted, where
        assert all(map(_is_sound, calls)), where


def _is_sound(call: Running) -> bool:
    """A true yes, or a refusal of the engine; nobody is sent away."""
    return call.is_true if call.said_yes else isinstance(call.answer, IdentityRefused)


@pytest.mark.parametrize("dies", range(_STEPS + 1))
@pytest.mark.parametrize("words", _PAIRS, ids=" and ".join)
def test_the_last_administrator_stays_in_without_a_mark(
    by_hand: _Make, words: list[str], dies: int
) -> None:
    """Also when the first call stopped at some request, and was sent again."""
    for order in orders(_STEPS, 2):
        world = by_hand()
        world.is_needed = True
        first = Running(world, words[0], Caller(world, dies))
        overlapping([first, Running(world, words[1])], order)
        again = alone(world, words[0])
        where = (words, dies, order, first.answer, again.answer, world.marks)
        assert world.status == "active", where
        assert (words[0] in _KEEPS_IN) is again.said_yes, where
        assert world.marks.state is Standing.FREE, where


@pytest.mark.parametrize("how", ["never", "done", "later"])
@pytest.mark.parametrize("words", _PAIRS, ids=" and ".join)
def test_an_outage_at_any_request_leaves_nobody_alone(
    by_hand: _Make, words: list[str], how: str
) -> None:
    """The first call gets no answer from some request on; then it is sent again."""
    for before, dies in itertools.product(_BEFORE, range(1, _STEPS + 1)):
        for order in orders(_STEPS, 2):
            world = _start(by_hand, before)
            stopped = Running(world, words[0], Caller(world, dies, how))
            other = Running(world, words[1])
            overlapping([stopped, other], order)
            where = (before, words, dies, order, stopped.answer, other.answer)
            assert other.is_honest and stopped.is_honest, where
            # Out with nobody's mark, or in with one: only while a call is written down,
            # or when arbora's word was done although nobody could write it down.
            by_word = world.marks.state is Standing.FREE and words[0] in _TAKES_OUT
            assert world.is_true or world.marks.under_way or by_word, where
            again = alone(world, words[0])
            assert again.is_honest, where
            assert world.is_true, where


@pytest.mark.parametrize("how", ["never", "done", "later"])
@pytest.mark.parametrize("words", _PAIRS, ids=" and ".join)
def test_one_lost_answer_never_costs_an_administrator_the_truth(
    by_hand: _Make, words: list[str], how: str
) -> None:
    """Only one answer is missing. Whom an administrator put out is out and marked."""
    for before, dies in itertools.product(_BEFORE, range(1, _STEPS + 1)):
        for order in orders(_STEPS, 2):
            world = _start(by_hand, before)
            slow = Running(world, words[0], Caller(world, dies, how, once=True))
            other = Running(world, words[1])
            overlapping([slow, other], order)
            where = (before, words, dies, order, slow.answer, other.answer)
            assert slow.is_honest, where
            if words[0] in _TAKES_OUT:
                # It may have put the person out off the record, just after the other
                # call was done. That counts as the later word, and it is marked now.
                assert _is_sound(slow) and world.is_true, where
            else:
                assert other.is_honest, where


@pytest.mark.parametrize("words", _PAIRS, ids=" and ".join)
def test_a_call_that_was_held_up_too_long_changes_nothing(
    by_hand: _Make, words: list[str]
) -> None:
    """The other call no longer waits for it, so it must not go on either."""
    for before, steps in itertools.product(_BEFORE, range(1, _STEPS + 1)):
        world = _start(by_hand, before)
        slow = Running(world, words[0])
        slow.takes(steps)
        if slow.is_done or slow.sets:
            continue  # A request that is out has its own limit of time.
        world.now_ms += _OVER_MS
        other = alone(world, words[1])
        where = (before, steps, other.answer)
        assert _goes_on_unseen(slow) is False, where
        # An error leaves the call on the record, and its repeat finishes the work.
        unfinished = world.marks.under_way and not slow.said_yes
        assert world.is_true or unfinished, where
        assert slow.is_honest and other.is_honest, where


def _goes_on_unseen(call: Running) -> bool:
    """Whether a call changed the account while nobody was told to wait for it."""
    unseen = False
    while not call.is_done:
        call.go_on()
        unseen |= call.sets and not call.is_awaited and not call.is_done
    return unseen
