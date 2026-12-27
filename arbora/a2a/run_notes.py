"""The notes on a run: paused, resumed, stopped (ARBORA-CAPACITY-R756).

Only arbora's process may write to the record of a run. So a pause or a stop goes out as
the process, for a run that the engine says the caller submitted, or for an administrator,
and changes nothing but these notes.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from arbora.work_items import PAUSE_END_KEY, PAUSE_HOLD_KEY, PAUSE_KEY, STOP_KEY

from .run_worker import RunWorkerRefused

__all__ = ["RunNotes"]

_NOTES = frozenset({PAUSE_KEY, PAUSE_END_KEY, PAUSE_HOLD_KEY, STOP_KEY})


def _submitter_of(row: Mapping[str, Any]) -> dict[str, Any]:
    """Who submitted the item, as the engine says; empty when it names nobody."""
    return dict(row.get("submitter") or {})


def _meant(submitter: str, tenant: str, everybody: bool) -> dict[str, str]:
    """Whose runs: the caller's own, or for an administrator every run of the tenant."""
    whose = {"tenant": tenant}
    return whose if everybody else {**whose, "principal": submitter}


class RunNotes:
    """The calls that a note needs, for the runs of one submitter.

    ``door`` holds the engine's WorkItem calls under the process identity.
    """

    def __init__(
        self, door: Any, *, submitter: str, tenant: str, everybody: bool = False
    ) -> None:
        self._door = door
        self._everybody = everybody
        #: What the engine says of a run that the caller may write on.
        self._meant = _meant(submitter, tenant, everybody)

    @property
    def work_items(self) -> RunNotes:
        return self

    def get(self, *, tenant: str, work_item_id: str) -> Any:
        """A run of the submitter with the end of its hold; ``None`` for any other item."""
        if tenant != self._meant["tenant"]:
            return None
        row = self._door.get(
            tenant=tenant,
            work_item_id=work_item_id,
            include_submitter=True,
            include_lease_expiry=True,
        )
        return row if self._is_own(row) else None

    def list(self, *, tenant: str, **asked: Any) -> Any:
        """A page of the runs of the tenant, for an administrator only."""
        if not self._everybody or tenant != self._meant["tenant"]:
            raise RunWorkerRefused("RUN_NOT_FOUND")
        page = dict(self._door.list(tenant=tenant, **asked))
        ids = [str(row["work_item_id"]) for row in page["items"]]
        # The engine names the submitter only in the answer for one item.
        rows = [self.get(tenant=tenant, work_item_id=item_id) for item_id in ids]
        return {**page, "items": [row for row in rows if row is not None]}

    def _is_own(self, row: Mapping[str, Any] | None) -> bool:
        return row is not None and self._meant.items() <= _submitter_of(row).items()

    def cas_metadata(self, **fields: Any) -> Any:
        """Write the notes; every other key keeps the value that was read."""
        before, after = fields["expected_metadata"], fields["set_metadata"]
        changed = {k for k in {*before, *after} if before.get(k) != after.get(k)}
        if changed - _NOTES:
            raise RunWorkerRefused("RUN_RECORD_PROTECTED")
        own = self.get(tenant=fields["tenant"], work_item_id=fields["work_item_id"])
        if own is None:
            raise RunWorkerRefused("RUN_NOT_FOUND")
        return self._door.cas_metadata(**fields)
