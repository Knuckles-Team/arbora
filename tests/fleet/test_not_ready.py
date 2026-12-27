"""A connector that is not ready names its real state (ARBORA-FLEET-R101.56)."""

from __future__ import annotations

from collections.abc import Callable
from functools import partial
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.errors import _DETAIL_PROJECTORS, ArboraErrorCode
from arbora.api.invoke.pipeline import OperationRefused
from arbora.fleet import evidence_first, release_proof
from arbora.fleet.asked_calls import AskedCalls
from arbora.fleet.configured_fleet import ConfiguredView
from arbora.fleet.gateway_ops import _refuse_unread
from arbora.fleet.not_ready import (
    MASS_WITHDRAWAL_CODE,
    Reading,
    not_known,
    note_answer,
    note_stopped,
    note_through,
    reading,
)
from arbora.fleet.onboarding_pass import OnboardingReport, _report
from arbora.fleet.onboarding_steps import OnboardingStepRefused, ServerNotAnswering
from tests.fleet.test_only_a_person import OWN, PROOF, Effect, _declared
from tests.fleet.test_release_proof import ONE, _info, _view
from tests.fleet.test_unread_connector import _Started

pytestmark = pytest.mark.spec("ARBORA-FLEET-R101.56")


def _refusal(*violations: str) -> OnboardingStepRefused:
    fault = OnboardingStepRefused("import", "PACK_REJECTED", "no")
    fault.violations = violations
    return fault


@pytest.fixture
def view(tmp_path: Any) -> ConfiguredView:
    """A proven connector whose answer arbora dropped: the engine holds another pack."""
    found = _view(tmp_path, one=ONE)
    found.replace(())
    release_proof.keep_proof("one", "evidence:1")
    return found


def _told(call: Callable[[], None]) -> dict[str, Any]:
    """What a person and a run read of the refusal."""
    with pytest.raises(OperationRefused) as refused:
        call()
    assert refused.value.code == "UNAVAILABLE"
    return _DETAIL_PROJECTORS[ArboraErrorCode.UNAVAILABLE](refused.value.details)


def _call_a_read() -> None:
    _refuse_unread("one", _Started().tool())


@pytest.mark.parametrize(
    ("fault", "state", "cause", "says"),
    [
        (
            _refusal("PACK_TOOL_WITHOUT_SCOPE"),
            Reading.REFUSED,
            "pack_tool_without_scope",
            "was refused",
        ),
        (_refusal(), Reading.REFUSED, "pack_rejected", "was refused"),
        (
            _refusal(MASS_WITHDRAWAL_CODE),
            Reading.WAITS,
            "pack_mass_withdrawal",
            "waits for an operator",
        ),
        (ServerNotAnswering("one"), Reading.SILENT, None, "no usable answer"),
        (ConnectionError("gone"), Reading.SILENT, None, "no usable answer"),
    ],
)
def test_a_call_names_why_the_pack_does_not_come(
    view: ConfiguredView, fault: Exception, state: Reading, cause: Any, says: str
) -> None:
    assert _told(_call_a_read)["reason"] == Reading.BEING_READ
    onboarding: Any = SimpleNamespace(surfaces={})
    _report(onboarding, OnboardingReport(), "one", False, fault)

    told = _told(_call_a_read)
    assert (told["reason"], told.get("cause")) == (state.value, cause)
    assert says in told["next_step"] and told["next_step"].startswith(
        "Nothing was sent"
    )
    assert "retry_after_s" not in told and "try again" not in told["next_step"]


def test_a_pack_that_comes_through_ends_the_state(view: ConfiguredView) -> None:
    note_stopped("one", _refusal())
    note_through("one")
    assert reading("one").state is Reading.BEING_READ
    note_stopped("one", _refusal())
    view.drop_proof("one")  # another release is there, and its pack is still to come
    assert reading("one").state is Reading.BEING_READ


def test_an_answer_ends_the_silence_and_not_a_refusal(view: ConfiguredView) -> None:
    note_stopped("one", _refusal())
    note_answer("one", {"error": "timeout after 5s"})
    assert reading("one").state is Reading.SILENT
    note_answer("one", _info())
    assert reading("one").state is Reading.REFUSED


def test_while_arbora_still_asks_a_silent_connector_it_is_being_read(
    view: ConfiguredView,
) -> None:
    """At a start a connector may come up later; the work of the pass is bounded."""
    note_answer("one", {"error": "refused"})
    view.works_on = {"one": True}.__getitem__
    assert reading("one").state is Reading.BEING_READ
    view.works_on = {"one": False}.__getitem__
    assert reading("one").state is Reading.SILENT


def test_a_connector_that_does_not_show_its_release_is_named_silent(
    view: ConfiguredView,
) -> None:
    """Its pack is recorded, and the proof of this start does not come."""
    first = evidence_first.ReleaseFirst(lambda _name: "digest")
    first.expect(["one"])
    evidence_first.install_release_first(first)
    call = partial(evidence_first.refuse_unproven, "one")
    assert _told(call)["reason"] == "release_is_being_checked"
    first.fire("one", evidence_first.ReleaseEvent.NO_ANSWER)
    assert _told(call)["reason"] == Reading.SILENT


def test_a_pack_whose_last_check_failed_asks_no_person(tmp_path: Any) -> None:
    """It was imported and never settled, so each tool of it counts as unknown."""
    from arbora.fleet.settled_effects import hold_effects, settle_effects

    _view(tmp_path, **{OWN: ONE}).replace(())
    release_proof.keep_proof(OWN, PROOF)
    calls = AskedCalls(lambda _: "", _declared(evidence=PROOF))
    hold_effects(OWN)
    note_stopped(OWN, _refusal())
    told = _told(lambda: calls.require_pack(OWN, Effect.DESTRUCTIVE))
    assert told["reason"] == Reading.REFUSED
    calls.require_pack(OWN, Effect.WRITE)
    settle_effects(OWN, PROOF, "digest")
    calls.require_pack(OWN, Effect.DESTRUCTIVE)


def test_the_connectors_without_a_pack_are_named_for_a_list(
    view: ConfiguredView,
) -> None:
    """ARBORA-OPS-R020.6.16: a list says which connectors it knows nothing about."""
    view.works_on = lambda _name: False
    assert not_known() == ()
    view.works_on = lambda name: name == "one"
    assert not_known() == ("one",)
    view.works_on = lambda _name: False
    note_stopped("one", _refusal())
    assert not_known() == ("one",)
    note_through("one")
    note_answer("one", {"error": "timeout after 5s"})
    assert not_known() == ("one",)
