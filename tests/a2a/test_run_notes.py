"""A person pauses and stops only their own runs, and changes nothing else in them."""

from __future__ import annotations

from typing import Any

import pytest

from arbora import work_items
from arbora.a2a.run_notes import RunNotes
from arbora.a2a.run_worker import RunWorkerRefused
from arbora.security.session import use_session
from tests.a2a.test_operation_bridge import session

pytestmark = pytest.mark.spec("ARBORA-CAPACITY-R756")
WHO = session(frozenset({"kg:write"}))
ME = {"principal": "person:one", "tenant": str(WHO.tenant)}


class Door:
    """The engine under the process identity: it writes to every run of the tenant."""

    def __init__(self, submitter: dict[str, str]) -> None:
        self.row: dict[str, Any] = {
            "work_item_id": "run",
            "status": "running",
            "submitter": submitter,
            "metadata": {"a2a_owner_ref": "me"},
        }

    def get(self, **asked: Any) -> dict[str, Any]:
        assert asked["include_submitter"] is asked["include_lease_expiry"] is True
        return dict(self.row)

    def cas_metadata(self, **fields: Any) -> dict[str, str]:
        self.row["metadata"] = dict(fields["set_metadata"])
        return {"outcome": "applied"}


class Engine:
    """The engine of the caller, who may write to no record of a run."""

    def __init__(self, door: Door) -> None:
        self._door = door

    def run_notes(self) -> RunNotes:
        return RunNotes(self._door, submitter=ME["principal"], tenant=ME["tenant"])


def test_a_person_pauses_and_stops_their_own_run() -> None:
    door = Door(ME)
    with use_session(WHO):
        assert work_items.write_pause(Engine(door), "run", paused=True)
        assert work_items.paused_at(door.row) is not None
        assert work_items.write_pause(Engine(door), "run", paused=False)
        assert work_items.note_stop(Engine(door), "run")
    assert work_items.paused_at(door.row) is None
    assert "run" in work_items.stops_of(door.row)
    assert door.row["metadata"]["a2a_owner_ref"] == "me"


def test_the_run_of_somebody_else_is_not_there() -> None:
    door = Door({**ME, "principal": "person:two"})
    before = dict(door.row)
    with use_session(WHO):
        assert not work_items.write_pause(Engine(door), "run", paused=True)
        assert not work_items.note_stop(Engine(door), "run")
    assert door.row == before


def test_a_note_changes_nothing_else_in_the_record() -> None:
    door = Door(ME)
    with pytest.raises(RunWorkerRefused, match="RUN_RECORD_PROTECTED"):
        Engine(door).run_notes().cas_metadata(
            tenant=ME["tenant"],
            work_item_id="run",
            expected_metadata=door.row["metadata"],
            set_metadata={"a2a_owner_ref": "somebody"},
        )
