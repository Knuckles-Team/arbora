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
    Called,
    CallEvent,
    CallEventIllegal,
    Earlier,
    OpenCall,
    OpenCalls,
    asked_by,
    asked_fields,
    next_state,
)
from arbora.api.registry import Effect
from tests.api._journal_items import PROCESS_CLAIMS, JournalItems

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


def _reserved(shop: Shop, who: str = "person:ed", tool: str = "wipe") -> None:
    """A call that began and has written nothing since."""
    called = Called("tenant:one", who, f"fleet.call:shop:{tool}", "plan:other")
    asyncio.run(shop.host.services.effects.reserve(f"{who}{tool}", "binding", called))


def test_a_call_waits_while_another_one_of_the_tool_runs(shop: Shop) -> None:
    """The one before may do the same, also when it is worded in another way."""
    _reserved(shop)
    ref = ""
    for passed_ms in (0, 60_000, 240_000):
        shop.host.clock.now += passed_ms
        ref, waits = shop.call()
        assert (waits.code, shop.sent) == ("CAPACITY_THROTTLED", 0)
        assert waits.details["reason"] == "earlier_call_runs"
        assert "Try again later" in waits.details["next_step"]
    # Another tool does not wait, and nobody was asked meanwhile.
    assert shop.call("sweep")[1].code == "OK"
    assert shop.sent == 1
    # The same plan runs as soon as the call before it is over.
    row = next(iter(shop.host.items.rows.values()))
    row["metadata"]["call"] = "closed"
    assert shop.call(plan_ref=ref)[1].code == "OK"


def test_a_call_that_arbora_died_under_waits_for_a_person(shop: Shop) -> None:
    _reserved(shop)
    shop.host.clock.now += CALL_OVER_MS + 1
    assert shop.call()[1].code == "APPROVAL_REQUIRED"


def test_a_person_who_approves_does_not_close_a_call_that_still_runs(
    shop: Shop,
) -> None:
    _reserved(shop)
    ref, _waits = shop.call()
    shop.host.approve(ref, "operator")
    assert shop.call(plan_ref=ref)[1].code == "OK"
    assert shop.call()[1].code == "CAPACITY_THROTTLED"


def test_the_open_call_of_another_person_does_not_count(shop: Shop) -> None:
    _reserved(shop, "person:other")
    assert shop.call()[1].code == "OK"
    shop.host.clock.now += CALL_OVER_MS + 1
    assert shop.call()[1].code == "OK"


@pytest.mark.parametrize("tool", ["wipe and sweep", "a and b and c"])
def test_a_tool_may_have_the_word_and_in_its_name(shop: Shop, tool: str) -> None:
    shop.host.effects[tool] = Effect.DESTRUCTIVE
    _reserved(shop, tool=tool)
    assert shop.call(tool)[1].code == "CAPACITY_THROTTLED"


def test_a_connector_under_a_second_server_name_is_the_same_one() -> None:
    names = {"shop": "shop-connector", "shop-2": "shop-connector", "else": "other"}
    first, second, other, unknown = (
        asked_fields(Called("t", "p", f"fleet.call:{server}:wipe"), known)
        for server, known in (
            ("shop", names.__getitem__),
            ("shop-2", names.__getitem__),
            ("else", names.__getitem__),
            ("shop", lambda _server: ""),
        )
    )
    assert first["asked"] != second["asked"] and first["alike"] == second["alike"]
    assert other["alike"] != first["alike"] and unknown["alike"] == ""


async def test_the_open_call_under_another_server_name_is_found() -> None:
    items = JournalItems(lambda: 1_000)

    def connector_of(_server: str) -> str:
        return "shop-connector"

    journal = EgEffectJournal(
        items.client, claims=lambda: PROCESS_CLAIMS, connector_of=connector_of
    )
    await journal.reserve("k", "b", Called("t", "p", "fleet.call:shop:wipe", "plan:a"))
    calls = OpenCalls(items.client, lambda: PROCESS_CLAIMS, connector_of)
    grant = {"tenant": "t", "principal": "p", "gate_subject": "fleet.call:shop-2:wipe"}
    plan = {"lease_id": "plan:b", "grant": grant}
    assert await calls.earlier(plan, 1_000) is Earlier.RUNNING
    assert await calls.earlier({**plan, "lease_id": "plan:a"}, 1_000) is Earlier.NONE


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
    pairs = (("a", "b"), ("b", "b"), ("b", "a"))
    named = {asked_by(tenant, who, "fleet.call:s:t") for tenant, who in pairs}
    assert len(named) == 3
