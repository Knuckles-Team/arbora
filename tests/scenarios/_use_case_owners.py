"""Whose call it was that came to a system (ARBORA-ACCEPTANCE-R007.1).

The cases run at the same time, and two of them can call the same tool. A system does not
know who asks. The record of a run says which tool it called, since when it ran and when
the call ended. So a call that came belongs to one recorded call, and a recorded call
explains one that came. A step that a case skipped is never filled by the call of another.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

__all__ = ["Recorded", "owners"]

Row = Mapping[str, Any]


@dataclass(frozen=True, slots=True)
class Recorded:
    """One call of a case that came to a system, as its record says it."""

    case: str
    place: tuple[str, str]
    #: When the run began, and when the call was over, in seconds.
    since: float
    until: float

    def explains(self, row: Row) -> bool:
        there = (str(row["connector"]), str(row["tool"])) == self.place
        return there and self.since <= row["at"] <= self.until


class _Pairs:
    """Pairs of a row and a record, as many as there can be."""

    def __init__(self) -> None:
        self.row_of: dict[int, int] = {}

    def add(self, row: int, records: Mapping[int, Sequence[int]]) -> bool:
        return self._place(row, records, set())

    def _place(
        self, row: int, records: Mapping[int, Sequence[int]], tried: set[int]
    ) -> bool:
        for record in records[row]:
            if record in tried:
                continue
            tried.add(record)
            holder = self.row_of.get(record)
            if holder is None or self._place(holder, records, tried):
                self.row_of[record] = row
                return True
        return False


def owners(
    recorded: Sequence[Recorded],
    rows: Sequence[Row],
    fits: Callable[[str, Row], bool],
) -> dict[int, str]:
    """The case of each row, by the number of the row; a row of nobody is left out.

    ``fits`` says whether a case has a step for the arguments of a row. It only decides
    between records that explain the row equally well.
    """

    def explaining(row: Row) -> list[int]:
        return [n for n, one in enumerate(recorded) if one.explains(row)]

    def fitting(row: Row) -> list[int]:
        return [n for n in explaining(row) if fits(recorded[n].case, row)]

    best = {number: fitting(row) for number, row in enumerate(rows)}
    wanted = {
        number: [*best[number], *explaining(row)] for number, row in enumerate(rows)
    }
    pairs = _Pairs()
    left = [number for number in best if not pairs.add(number, best)]
    for number in left:
        pairs.add(number, wanted)
    return {row: recorded[record].case for record, row in pairs.row_of.items()}
