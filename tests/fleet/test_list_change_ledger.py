"""List-changed delivery is one machine per session and surface (ARBORA-FLEET-R102.1)."""

from __future__ import annotations

import itertools
import re
from pathlib import Path

import pytest

from arbora.fleet import session_loads
from arbora.fleet.session_loads import SessionLoads
from arbora.fleet.session_notifications import (
    CHANGE_DELIVERY_TRANSITION_ILLEGAL,
    DOOR,
    EDGES,
    ChangeDeliveryEvent,
    ChangeDeliveryState,
    ChangeDeliveryTransitionIllegal,
    ChangeSurface,
    ListChangeLedger,
    publish,
    transition,
)

pytestmark = pytest.mark.spec("ARBORA-FLEET-R102.1")

S = ChangeDeliveryState
_LEGAL = [
    pytest.param(state, event, target, id=f"{state.value}-{event.value}")
    for (state, event), target in EDGES.items()
]


@pytest.mark.parametrize(("state", "event", "target"), _LEGAL)
def test_legal_edge(
    state: ChangeDeliveryState, event: ChangeDeliveryEvent, target: ChangeDeliveryState
) -> None:
    assert transition(state, event) is target


def test_every_illegal_pair_is_refused() -> None:
    for state, event in itertools.product(ChangeDeliveryState, ChangeDeliveryEvent):
        if (state, event) in EDGES:
            continue
        with pytest.raises(ChangeDeliveryTransitionIllegal) as refused:
            transition(state, event)
        assert refused.value.code == CHANGE_DELIVERY_TRANSITION_ILLEGAL
        assert refused.value.machine == "ChangeDelivery"
        assert (refused.value.from_state, refused.value.event) == (
            state.value,
            event.value,
        )


def test_the_ledger_walks_the_edges_per_session_and_surface() -> None:
    ledger = ListChangeLedger()
    ledger.changed(["a", "b"], ChangeSurface.PROMPTS)
    assert ledger.state("a", ChangeSurface.PROMPTS) is S.OWED
    assert ledger.state("a", ChangeSurface.TOOLS) is S.IDLE
    ledger.changed(["a"], ChangeSurface.PROMPTS)
    stale, current = 1, ledger.owed_generation("a", ChangeSurface.PROMPTS)
    assert current == 2
    # An acknowledgement of an older revision leaves the newer one owed.
    ledger.delivered("a", stale, ChangeSurface.PROMPTS)
    assert ledger.state("a", ChangeSurface.PROMPTS) is S.OWED
    ledger.delivered("a", current or 0, ChangeSurface.PROMPTS)
    assert ledger.state("a", ChangeSurface.PROMPTS) is S.IDLE
    assert ledger.state("b", ChangeSurface.PROMPTS) is S.OWED
    ledger.session_closed("b")
    assert not ledger.has_pending("b")


async def test_a_failed_send_is_retried_on_the_next_request() -> None:
    ledger = ListChangeLedger()
    sends: list[str] = []
    broken = True

    async def send() -> None:
        sends.append("try")
        if broken:
            raise ConnectionError

    ledger.changed([DOOR], ChangeSurface.PROMPTS)
    assert await publish(ledger, ChangeSurface.PROMPTS, send) is False
    assert ledger.state(DOOR, ChangeSurface.PROMPTS) is S.FAILED
    broken = False
    assert await publish(ledger, ChangeSurface.PROMPTS, send) is True
    assert ledger.state(DOOR, ChangeSurface.PROMPTS) is S.IDLE
    assert sends == ["try", "try"]
    # Nothing owed: nothing is sent.
    assert await publish(ledger, ChangeSurface.PROMPTS, send) is True
    assert sends == ["try", "try"]


def test_a_session_whose_notice_failed_owes_it_again_after_its_next_request() -> None:
    loads = SessionLoads()
    loads.load("s", ["tool-a"])
    loads.notification("s", False)
    assert loads.changes.state("s") is S.FAILED
    assert loads.status("s")["list_changed_pending"] is True
    loads.requested("s")
    assert loads.changes.state("s") is S.OWED
    loads.redelivered("s", True)
    assert loads.changes.state("s") is S.IDLE
    assert loads.status("s")["list_changed_pending"] is False


def test_no_boolean_pending_flag_remains() -> None:
    source = Path(session_loads.__file__).read_text(encoding="utf-8")
    assert not re.search(r"\bpending_changed\b|\bnotification_sent\s*:\s*bool", source)
    package = Path(session_loads.__file__).parent
    assert "SessionCatalogNotifications" not in "".join(
        path.read_text(encoding="utf-8") for path in package.glob("*.py")
    )
