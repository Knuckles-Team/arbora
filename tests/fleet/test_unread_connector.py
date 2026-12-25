"""Nobody is asked about a tool that arbora has not read since the start (R101.27)."""

from __future__ import annotations

from contextlib import nullcontext
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.errors import _DETAIL_PROJECTORS, ArboraErrorCode, FleetRefusal
from arbora.api.invoke.pipeline import OperationRefused
from arbora.fleet import catalog_sources, gateway_ops, release_proof
from arbora.fleet.catalog_items import items_from_child_probe
from arbora.fleet.gateway_ops import (
    _CHANGED,
    AdmittedTool,
    _described,
    _refuse_changed,
    _refuse_unread,
)
from arbora.fleet.multiplexer_ops import PACK_NOT_READ, PACK_SERVED, _served_when_read
from arbora.fleet.unsent import unsent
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
    assert refused.value.details["reason"] == "connector_is_being_read"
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


@pytest.mark.spec("ARBORA-FLEET-R101.55")
def test_a_proven_connector_whose_answer_was_dropped_asks_no_person(
    tmp_path: Any,
) -> None:
    """The engine holds another pack, so the answer before it says nothing any more."""
    _view(tmp_path, one=ONE).replace(())
    release_proof.keep_proof("one", "evidence:1")
    started = _Started()
    with pytest.raises(OperationRefused) as refused:
        _refuse_unread("one", started.tool())
    assert refused.value.details["reason"] == "connector_is_being_read"

    release_proof.note_live_effects("one", _info())
    _refuse_unread("one", started.tool())
    assert started.tool().attended_only is False


def test_a_server_that_the_deployment_does_not_name_is_not_waited_for(
    tmp_path: Any,
) -> None:
    _view(tmp_path, one=ONE).replace(())
    assert not release_proof.is_unread("two")
    _refuse_unread("two", SimpleNamespace(release=""))  # type: ignore[arg-type]


@pytest.mark.spec("ARBORA-FLEET-R101.55")
@pytest.mark.parametrize("proven", [True, False])
def test_a_connector_that_said_nothing_in_time_asks_no_person(proven: bool) -> None:
    """Neither to one with a proof whose pack is not in yet, nor to one without."""
    read = items_from_child_probe("one", _info())[0]
    item = (
        replace(read, effect_override="destructive", unproven_floor="read")
        if proven
        else release_proof.unproven(read)
    )
    told = release_proof.as_declared_to(item, {})
    with pytest.raises(OperationRefused) as refused:
        _refuse_unread("one", _described(told, "one", item.name, ()))
    assert refused.value.details["reason"] == "connector_is_being_read"
    answered = release_proof.as_declared_to(item, {item.name: "read"})
    _refuse_unread("one", _described(answered, "one", item.name, ()))


@pytest.mark.spec("ARBORA-FLEET-R101.55")
@pytest.mark.parametrize("changed", [*_CHANGED.values(), "whether it needs a person"])
def test_a_change_since_the_admission_reaches_the_caller(changed: str) -> None:
    with pytest.raises(OperationRefused) as refused:
        _refuse_changed("one", changed)
    told = _DETAIL_PROJECTORS[ArboraErrorCode.UNAVAILABLE](refused.value.details)
    assert told["reason"] == "changed_since_it_was_admitted"
    assert changed in told["next_step"]


@pytest.mark.spec("ARBORA-FLEET-R101.26")
async def test_only_arbora_can_say_that_nothing_was_sent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The caller is told to come again; a connector that says the same is a refusal."""
    answer: Any = unsent("its proven release")

    async def call(*_args: Any, **_named: Any) -> Any:
        return answer

    monkeypatch.setattr(gateway_ops, "_verified_delegation", lambda _: nullcontext())
    mux = SimpleNamespace(call_admitted_child_once=call)
    send = gateway_ops.oauth_delegated_call_for_mux(mux)
    with pytest.raises(OperationRefused) as refused:
        await send("one", "read", {}, None)
    details = refused.value.details
    assert details["reason"] == "changed_since_it_was_admitted"
    assert details["retry_after_s"] == 1
    said = answer.model_dump(by_alias=True)
    plain: Any = type(answer).__mro__[1]
    answer = plain.model_validate(said)
    with pytest.raises(FleetRefusal):
        await send("one", "read", {}, None)
