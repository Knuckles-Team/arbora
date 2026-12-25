"""The bypass does not repeat a call that nobody knows the end of (R918.58)."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from test_bypass_approvals import Mode, _session

from arbora.api.domain.mcp_server.effect_journal import EgEffectJournal
from arbora.api.errors import FleetRefusal
from arbora.api.invoke.audit import CALL_OVER_MS
from arbora.api.invoke.open_calls import (
    CallEvent,
    CallEventIllegal,
    OpenCall,
    asked_by,
    next_state,
)
from arbora.api.registry import Effect
from tests.api._journal_items import PROCESS_CLAIMS

pytestmark = pytest.mark.spec("ARBORA-OPS-R918.58")

RULE = {"approver_roles": ["editors"], "expires_after_ms": 600_000}


def _call(tool: str = "wipe", path: str = "/a") -> dict[str, Any]:
    return {"server": "shop", "tool": tool, "arguments": {"path": path}}


class Shop(Mode):
    """The bypass is on, and the journal is the real one over the engine's work items."""

    def __init__(self, folder: Path) -> None:
        super().__init__(folder, {})
        tools = ("wipe", "sweep")
        self.host.__init__(  # type: ignore[misc]
            {},
            dict.fromkeys(tools, Effect.DESTRUCTIVE),
            bypass_folder=folder,
            built_in=True,
        )
        self.as_session(_session())
        journal = EgEffectJournal(self.host.items.client, claims=lambda: PROCESS_CLAIMS)
        self.host.services = replace(self.host.services, effects=journal)
        self.on()

    def call(self, *asked: str, plan_ref: str = "") -> tuple[str, Any]:
        params = _call(*asked)
        ref = plan_ref or self.host.planned("fleet.call", params)
        return ref, self.host.confirm("fleet.call", params, ref)

    def lose(self, code: str = "INDETERMINATE") -> None:
        self.host.connector.failure = FleetRefusal(code, "shop", "wipe")
        assert self.call()[1].code == code
        self.host.connector.failure = None


@pytest.fixture
def shop(tmp_path: Path) -> Any:
    made = Shop(tmp_path / "bypass")
    yield made
    made.off()


@pytest.mark.parametrize("code", ["INDETERMINATE", "TIMEOUT", "CHILD_NOT_EXECUTED"])
def test_a_new_plan_after_a_lost_answer_waits_for_a_person(
    shop: Shop, code: str
) -> None:
    shop.lose(code)
    shop.host.restart()  # nothing of this is in the memory of the process
    # A plan of its own with other arguments: the agent could word the same act anew.
    ref, waits = shop.call("wipe", "/a/")
    assert (waits.code, shop.sent) == ("APPROVAL_REQUIRED", 1)
    assert "Look at the target first" in waits.details["next_step"]
    assert shop.call("sweep")[1].code == "OK"
    # The person looked, so this call runs and the next one asks nobody.
    shop.host.approve(ref, "operator")
    assert shop.call("wipe", "/a/", plan_ref=ref)[1].code == "OK"
    assert shop.call("wipe", "/b")[1].code == "OK"


def test_an_answer_that_is_there_asks_nobody(shop: Shop) -> None:
    shop.host.connector.failure = FleetRefusal("DENIED", "shop", "wipe")
    assert shop.call()[1].code == "DENIED"
    shop.host.connector.failure = None
    assert shop.call()[1].code == "OK"


def test_a_call_that_arbora_died_under_waits_and_a_running_one_does_not(
    shop: Shop,
) -> None:
    asked = asked_by("tenant:one", "person:ed", "fleet.call:shop:wipe")
    asyncio.run(shop.host.services.effects.reserve("died", "binding", asked))
    assert shop.call()[1].code == "OK"  # it can still be running
    shop.host.clock.now += CALL_OVER_MS + 1
    assert shop.call()[1].code == "APPROVAL_REQUIRED"


def test_the_open_call_of_another_person_does_not_count(shop: Shop) -> None:
    asked = asked_by("tenant:one", "person:other", "fleet.call:shop:wipe")
    asyncio.run(shop.host.services.effects.reserve("other", "binding", asked))
    shop.host.clock.now += CALL_OVER_MS + 1
    assert shop.call()[1].code == "OK"


def test_a_journal_that_can_not_be_read_leaves_the_call_to_a_person(
    shop: Shop, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def fails(**_asked: Any) -> Any:
        raise ConnectionError("no engine")

    monkeypatch.setattr(shop.host.items, "list", fails)
    assert shop.call()[1].code == "APPROVAL_REQUIRED"


LEGAL = {
    ("running", "answer"): "closed",
    ("running", "lose"): "to_check",
    ("running", "look"): "closed",
    ("to_check", "look"): "closed",
}


@pytest.mark.parametrize("state", OpenCall)
@pytest.mark.parametrize("event", CallEvent)
def test_an_entry_moves_only_along_its_edges(state: OpenCall, event: CallEvent) -> None:
    wanted = LEGAL.get((state.value, event.value))
    if wanted is not None:
        assert next_state(state, event) == wanted
        return
    with pytest.raises(CallEventIllegal) as refused:
        next_state(state, event)
    assert (refused.value.state, refused.value.event) == (state, event)


def test_only_a_connector_call_is_named() -> None:
    assert asked_by("tenant:one", "person:ed", "memory.write") == ""
    assert len({asked_by(*who, "fleet.call:s:t") for who in ("ab", "bb", "ba")}) == 3
