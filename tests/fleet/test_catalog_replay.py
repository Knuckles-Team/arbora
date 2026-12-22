"""ARBORA-FLEET-R022: catalog changes replay from durable receipts."""

from __future__ import annotations

import pytest

from arbora.fleet.catalog_replay import (
    CatalogDeltaReceipt,
    CatalogReplayRefused,
    changed_items,
    next_position,
    receipts_from_rows,
    replay_deltas,
)


def _r(
    seq: int, connector: str, op: str = "upsert", **items: str
) -> CatalogDeltaReceipt:
    pairs = tuple(sorted(items.items()))
    return CatalogDeltaReceipt("acme", 1, seq, connector, op, pairs)  # type: ignore[arg-type]


SEQUENCE = [
    _r(1, "crm", read="d1", write="d1"),
    _r(2, "wiki", page="d1"),
    _r(3, "crm", read="d2"),
    _r(4, "wiki", "remove"),
]


def _row(receipt: CatalogDeltaReceipt) -> list[str]:
    """The receipt as the engine answers it: the values of its triples."""
    return [value[0] for _, _, value in receipt.triples()[1:]]


@pytest.mark.spec("ARBORA-FLEET-R022")
def test_replay_twice_same_state() -> None:
    state: dict[str, dict[str, str]] = {}
    applied: set[tuple[str, int, int, str]] = set()
    assert replay_deltas(SEQUENCE, state=state, applied=applied) == 4
    once = dict(state)
    assert once == {"crm": {"read": "d2"}}
    assert replay_deltas(SEQUENCE, state=state, applied=applied) == 0  # a no-op
    assert state == once
    fresh: dict[str, dict[str, str]] = {}
    replay_deltas(reversed(SEQUENCE), state=fresh, applied=set())  # order is by key
    assert fresh == once


@pytest.mark.spec("ARBORA-FLEET-R022")
def test_gap_and_digest_mismatch_refuse() -> None:
    with pytest.raises(CatalogReplayRefused) as gap:
        replay_deltas([_r(1, "crm"), _r(3, "wiki")], state={}, applied=set())
    assert gap.value.code == "CATALOG_REPLAY_GAP"
    row = _row(_r(1, "crm", read="d1"))
    assert receipts_from_rows([row]) == [_r(1, "crm", read="d1")]
    row[-1] = row[-1].replace("d1", "d9")  # an item digest that the receipt never had
    with pytest.raises(CatalogReplayRefused) as bad:
        receipts_from_rows([row])
    assert bad.value.code == "CATALOG_REPLAY_DIGEST_MISMATCH"


@pytest.mark.spec("ARBORA-FLEET-R022")
def test_a_change_names_the_items_that_changed() -> None:
    prior = {"same": "d1", "read": "d1", "gone": "d9"}
    current = {"same": "d1", "read": "d2", "new": "d3"}
    assert changed_items(prior, current) == {
        "new": "upsert",
        "read": "upsert",
        "gone": "remove",
    }
    assert changed_items(current, current) == {}
    assert next_position(SEQUENCE) == (1, 5)
