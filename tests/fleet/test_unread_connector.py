"""Nobody is asked about a tool that arbora has not read since the start (R101.27)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.invoke.pipeline import OperationRefused
from arbora.fleet import catalog_sources, release_proof
from arbora.fleet.catalog_items import items_from_child_probe
from arbora.fleet.gateway_ops import AdmittedTool, _described, _refuse_unread
from arbora.fleet.multiplexer_ops import PACK_NOT_READ, PACK_SERVED, _served_when_read
from tests.fleet.test_release_proof import CLAIMS, ONE, _info, _view

pytestmark = pytest.mark.spec("ARBORA-FLEET-R101.27")


class _Started:
    """Arbora after a start: the engine's rows are there, the connector's list is not."""

    def __init__(self) -> None:
        self.item = items_from_child_probe("one", _info())[0]
        self.before: dict[str, Any] = {}

    def tool(self) -> AdmittedTool:
        merged = {self.item.id: self.item}
        packs = release_proof.pack_effects(["one"], [self.item])
        self.before = catalog_sources._mark_unproven(merged, {}, packs, self.before)
        return _described(merged[self.item.id], "one", self.item.name, ())


def test_a_read_waits_for_the_first_list_and_asks_no_person(tmp_path: Any) -> None:
    _view(tmp_path, one=ONE).replace(())
    started = _Started()
    with pytest.raises(OperationRefused) as refused:
        _refuse_unread("one", started.tool())
    assert refused.value.code == "UNAVAILABLE"
    assert "being read" in str(refused.value.details["reason"])
    assert _served_when_read("one") == PACK_NOT_READ

    release_proof.note_live_effects("one", _info())
    tool = started.tool()
    _refuse_unread("one", tool)
    assert (tool.release, tool.attended_only) == ("unproven", False)
    assert _served_when_read("one") == PACK_SERVED


def test_a_destructive_tool_asks_once_it_was_read(tmp_path: Any) -> None:
    """The effect is the same before and after the read; the mark is not."""
    _view(tmp_path, one=ONE).replace(())
    started = _Started()
    assert started.tool().release == "unread"
    info = _info()
    for row in info["tools"]:
        row["annotations"] = {**CLAIMS, "readOnlyHint": False, "destructiveHint": True}
    release_proof.note_live_effects("one", info)
    tool = started.tool()
    _refuse_unread("one", tool)
    assert (tool.release, tool.attended_only) == ("unproven", True)


def test_a_failed_first_read_is_no_answer(tmp_path: Any) -> None:
    _view(tmp_path, one=ONE).replace(())
    release_proof.note_live_effects("one", {"error": "not reachable"})
    assert release_proof.is_unread("one")


def test_a_server_that_the_deployment_does_not_name_is_not_waited_for(
    tmp_path: Any,
) -> None:
    _view(tmp_path, one=ONE).replace(())
    assert not release_proof.is_unread("two")
    _refuse_unread("two", SimpleNamespace(release=""))  # type: ignore[arg-type]
