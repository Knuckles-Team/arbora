"""Each place that can stop a call before it is sent says so (ARBORA-FLEET-R101.26).

The caller learns three things at each place: a typed reason, that nothing was sent, and
whether the same call is worth another try.
"""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest
from fastmcp.exceptions import ToolError

from arbora.api.domain.fleet.error_budget import OutcomeClass, Partition
from arbora.api.domain.fleet.throttle_service import (
    STOPPED_HERE,
    CapacityThrottled,
    classify_outcome,
)
from arbora.api.errors import FleetRefusal, to_envelope
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.invoke.raised_refusals import typed_refusal
from arbora.api.registry import Effect
from arbora.fleet import release_proof
from arbora.fleet.child_resilience import MCPError
from arbora.fleet.configured_fleet import ConfiguredView
from arbora.fleet.server_registry import install_registry_view
from arbora.fleet.unsent import Why, unsent
from tests.fleet.test_running_call_admission import ONE, READ, _effect, _Fleet, fleet

__all__ = ["fleet"]

pytestmark = [
    pytest.mark.spec("ARBORA-FLEET-R101.26"),
    pytest.mark.usefixtures("stdio_fleet_authority"),
]


@pytest.fixture(autouse=True)
def _clean_view() -> Any:
    yield
    install_registry_view(None)


def _raises(fault: BaseException) -> Any:
    def opening() -> None:
        raise fault

    def place(held: _Fleet) -> None:
        held.while_opening = opening

    return place


def _no_entry(held: _Fleet) -> None:
    held.mux._install({})


def _changes_its_entry(held: _Fleet) -> None:
    held.while_opening = lambda: held.mux._install({"one": {**ONE, "timeout": 5}})


def _is_read_again(held: _Fleet) -> None:
    held.view = ConfiguredView({"one": held.view.configured["one"]})
    held.view.replace(())
    install_registry_view(held.view)
    details = {"release": release_proof.UNREAD, "attended_only": False}
    assert held.item is not None
    held.item = replace(held.item, details=details)


def _may_not_be_called(held: _Fleet) -> None:
    held.item = replace(READ, required_scopes=frozenset({"files:write"}))


def _offers_it_no_more(held: _Fleet) -> None:
    async def none(**_named: Any) -> Any:
        return SimpleNamespace(tools=[], next_cursor=None, nextCursor=None)

    held.list_tools = none  # type: ignore[method-assign]


CHANGED = "changed_since_it_was_admitted"
PLACES = {
    "the effect changed": (_effect, CHANGED, 1),
    "it is read again": (_is_read_again, "connector_is_being_read", 1),
    "the rights changed": (_may_not_be_called, CHANGED, 1),
    "the entry changed": (_changes_its_entry, CHANGED, 1),
    "the tool is gone": (_offers_it_no_more, CHANGED, 1),
    "no entry": (_no_entry, "connector_not_in_the_catalog", None),
    "not reached": (
        _raises(ConnectionRefusedError("refused")),
        "connection_not_opened",
        5,
    ),
    "an error of the connector while it opens": (
        _raises(MCPError(-32603, "not now")),
        "connection_not_opened",
        5,
    ),
    "too slow": (_raises(TimeoutError()), "connection_took_too_long", 5),
    "arbora refuses it": (
        _raises(ToolError("too large")),
        "call_could_not_be_made",
        None,
    ),
    "a fault of arbora": (_raises(ValueError("x")), "call_could_not_be_made", None),
}


@pytest.mark.parametrize("place", PLACES)
async def test_a_stopped_call_names_its_reason_and_what_to_do(fleet, place) -> None:
    stops, reason, again = PLACES[place]
    stops(fleet)
    with pytest.raises((OperationRefused, FleetRefusal)) as refused:
        await fleet.call(Effect.READ)
    raised: Any = refused.value
    _status, envelope = to_envelope(
        typed_refusal(raised),
        op="fleet.call",
        request_id="r",
        registry_digest="d",
    )
    error = envelope["error"]
    assert error["code"] == "UNAVAILABLE"
    assert error["details"]["reason"] == reason
    assert error["details"]["next_step"].startswith("Nothing was sent.")
    assert error["details"].get("retry_after_s") == again
    assert fleet.sent == []


def test_what_arbora_stops_by_itself_is_no_failure_of_the_connector() -> None:
    """Else a limit of arbora would lower the number of calls the connector may get."""
    own = {Why.CHANGED, Why.NOT_REPEATED, Why.NOT_CONFIGURED, Why.NOT_MADE}
    for why in Why:
        stopped = FleetRefusal("UNAVAILABLE", "s", "t", told=unsent("x", why).told())
        counted = classify_outcome(stopped) is OutcomeClass.RETRYABLE_SERVICE_ERROR
        assert counted is (why not in own), why
    assert {why.value for why in own} | {"connector_is_being_read"} == STOPPED_HERE


def test_a_connector_at_its_limit_says_the_same_three_things() -> None:
    full = CapacityThrottled.for_partition(Partition("t", "one", "read", "1"))
    refusal = OperationRefused(full.code, full.details)
    _status, envelope = to_envelope(
        typed_refusal(refusal), op="fleet.call", request_id="r", registry_digest="d"
    )
    details = envelope["error"]["details"]
    assert details["reason"] == "connector_at_its_limit"
    assert details["next_step"].startswith("Nothing was sent.")
    assert details["retry_after_s"] == 1
