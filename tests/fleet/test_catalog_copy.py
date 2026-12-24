"""The machine of the kept catalog: each move, each refusal, one writer."""

from __future__ import annotations

import asyncio
import contextlib
from itertools import product

import pytest

from arbora.api.domain.fleet.catalog_copy import (
    COPY_EDGES,
    COPY_INITIAL,
    CatalogCopy,
    CopyTransitionRefused,
    copy_transition,
)
from arbora.api.domain.fleet.catalog_copy import CopyEvent as E
from arbora.api.domain.fleet.catalog_copy import CopyState as S

pytestmark = pytest.mark.spec("ARBORA-FLEET-R067.3")
MOVES = [
    (S.NOTHING_READ, E.BEGIN, S.READING),
    (S.NOTHING_READ, E.FORGET, S.NOTHING_READ),
    (S.READING, E.DONE, S.READ),
    (S.READING, E.FAILED, S.NOTHING_READ),
    (S.READING, E.FAILED_AFTER_CHANGE, S.NOTHING_READ),
    (S.READING, E.FORGET, S.FORGOTTEN),
    (S.READ, E.BEGIN, S.READING_AGAIN),
    (S.READ, E.FORGET, S.NOTHING_READ),
    (S.READING_AGAIN, E.DONE, S.READ),
    (S.READING_AGAIN, E.FAILED, S.READ),
    (S.READING_AGAIN, E.FAILED_AFTER_CHANGE, S.NOTHING_READ),
    (S.READING_AGAIN, E.FORGET, S.FORGOTTEN),
    (S.FORGOTTEN, E.DONE, S.NOTHING_READ),
    (S.FORGOTTEN, E.FAILED, S.NOTHING_READ),
    (S.FORGOTTEN, E.FAILED_AFTER_CHANGE, S.NOTHING_READ),
    (S.FORGOTTEN, E.FORGET, S.FORGOTTEN),
]


async def _never() -> str:
    raise AssertionError("nothing is read here")


@pytest.mark.parametrize(("state", "event", "target"), MOVES)
def test_each_move(state: S, event: E, target: S) -> None:
    copy: CatalogCopy[str] = CatalogCopy(_never)
    assert copy.state is COPY_INITIAL is S.NOTHING_READ
    copy.state, copy._kept = state, (0.0, "catalog")
    copy._fire(event)
    assert copy.state is target
    kept = target in (S.READ, S.READING_AGAIN)
    assert copy.kept == ("catalog" if kept else None)


@pytest.mark.parametrize(
    ("state", "event"),
    sorted(set(product(S, E)) - {(state, event) for state, event, _ in MOVES}),
)
def test_every_other_event_is_refused(state: S, event: E) -> None:
    assert len(COPY_EDGES) == len(MOVES)
    with pytest.raises(CopyTransitionRefused) as refused:
        copy_transition(state, event)
    assert refused.value.code == "CATALOG_COPY_TRANSITION_ILLEGAL"
    assert (refused.value.from_state, refused.value.event) == (state, event)


async def test_a_forgotten_result_is_neither_served_nor_kept() -> None:
    """Also when the read ends after all, because it did not notice that it should stop."""
    gate = asyncio.Event()
    results = ["taken away", "present"]

    async def stubborn() -> str:
        result = results.pop(0)
        while not gate.is_set():
            with contextlib.suppress(asyncio.CancelledError):
                await gate.wait()
        return result

    copy: CatalogCopy[str] = CatalogCopy(stubborn)
    waits = [asyncio.create_task(copy.take(60.0)) for _ in range(3)]
    await asyncio.sleep(0)
    copy.forget()
    await asyncio.sleep(0)
    assert (copy.state, copy.kept) == (S.FORGOTTEN, None)
    gate.set()
    assert await asyncio.gather(*waits) == ["present"] * 3
    assert (copy.state, copy.kept, results) == (S.READ, "present", [])
