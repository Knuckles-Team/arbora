"""What a run asked for ends with a run that did not finish (ARBORA-OPS-R918.35)."""

from __future__ import annotations

import time
from types import SimpleNamespace
from typing import Any, cast

import pytest

from arbora.access.action_policy import DECISION_ALLOW, DECISION_QUEUE, ActionPolicy
from arbora.access.asking_run import RUN_ENDED, RUN_UNFINISHED, run_did_not_finish
from arbora.api.errors import to_envelope
from arbora.api.invoke.plan import EgPlanStore, bind_plan
from arbora.api.ops.approval_host import Approvals
from arbora.api.ops.approvals import handle_approvals_get
from arbora.core.run_graph import PARENT_KEY
from arbora.security.run_tool_subset import bind_run_tool_subset
from arbora.work_items import RUN_ITEM, STOP_KEY, WAITS_KEY
from tests.access.test_approval_leases import _held, _Host
from tests.access.test_shown_arguments import CALLER
from tests.api.approval_support import person_context
from tests.api.test_invoke_contract import FixtureLeases

pytestmark = pytest.mark.spec("ARBORA-OPS-R918.35")

RUN = "item-1"
PARAMS = {"theme": "dark"}
OP: Any = SimpleNamespace(
    only_a_person=False,
    pays=False,
    definition="",
    asked_because="",
    own_thing=None,
    id="op",
    effect=SimpleNamespace(value="destructive"),
    confirm=SimpleNamespace(value="console"),
    secret_arguments=None,
    plain_arguments=frozenset(),
    fixed_values=frozenset(),
)


class Runs:
    """The engine's record of the one run, or an engine that does not answer."""

    def __init__(self, status: str, until: int = 2**60) -> None:
        self.status, self.until = status, until
        self.asked: list[dict[str, Any]] = []
        self.said: dict[str, Any] = {}

    async def get(self, **which: Any) -> dict[str, Any] | None:
        self.asked.append(which)
        if self.status == "down":
            raise ConnectionError("the engine does not answer")
        row = {"status": self.status, "lease_expires_at_ms": self.until} | self.said
        return None if self.status == "absent" else row


@pytest.mark.parametrize(
    ("status", "until", "gone"),
    [
        ("succeeded", 0, False),
        ("running", 11, False),
        ("leased", 11, False),
        ("running", 10, True),
        ("ready", 11, True),
        ("failed", 11, True),
        ("dead_letter", 11, True),
        ("cancelled", 11, True),
        ("absent", 11, True),
    ],
)
async def test_the_record_of_the_run_decides(status, until, gone) -> None:
    runs = Runs(status, until)
    assert await run_did_not_finish(runs, "t", {"asked_by_run": RUN}, 10) is gone
    assert runs.asked == [
        {"tenant": "t", "work_item_id": RUN, "include_lease_expiry": True}
    ]


WAITS = {WAITS_KEY: {"action_approval:one": "digest"}}


@pytest.mark.spec("ARBORA-OPS-R918.35", "ARBORA-PTE-R005.1")
@pytest.mark.parametrize(
    ("said", "gone"),
    [
        ({"metadata": WAITS}, False),
        ({"metadata": {WAITS_KEY: {}}}, True),
        ({"metadata": WAITS | {STOP_KEY: {RUN: 1}}}, True),
        ({"metadata": WAITS, "cancel_requested": True}, True),
    ],
    ids=["waits", "waits for nothing", "was stopped", "was cancelled"],
)
async def test_a_run_that_was_put_aside_stands_until_its_person_decides(
    said: dict[str, Any], gone: bool
) -> None:
    runs = Runs("running", 10)
    runs.said = {"work_item_id": RUN, **said}
    assert await run_did_not_finish(runs, "t", {"asked_by_run": RUN}, 11) is gone


def _row_of(name: str, metadata: dict[str, Any]) -> dict[str, Any]:
    row = {"work_item_id": RUN_ITEM + name, "status": "running"}
    return {**row, "metadata": metadata}


def _below(name: str) -> dict[str, Any]:
    return {PARENT_KEY: {"run_id": name}}


class Tree:
    """The records of a waiting step, the agent above it, and the first run."""

    def __init__(self, **first: Any) -> None:
        self.rows = {
            RUN_ITEM + "first": {**_row_of("first", {}), **first},
            RUN_ITEM + "middle": _row_of("middle", _below("first")),
            RUN_ITEM + "step": _row_of("step", _below("middle") | WAITS),
        }

    async def get(self, **which: Any) -> dict[str, Any] | None:
        return self.rows.get(which["work_item_id"])


def _stop_of(name: str) -> dict[str, Any]:
    return {"metadata": {STOP_KEY: {RUN_ITEM + name: 1}}}


@pytest.mark.spec("ARBORA-OPS-R918.35", "ARBORA-PTE-R005.1")
@pytest.mark.parametrize(
    ("first", "gone"),
    [
        ({}, False),
        (_stop_of("first"), True),
        (_stop_of("middle"), True),
        (_stop_of("step"), True),
        (_stop_of("another"), False),
        ({"cancel_requested": True}, True),
        ({"status": "failed"}, True),
        ({"metadata": {PARENT_KEY: {"run_id": "step"}}}, True),
        ({"metadata": {PARENT_KEY: {"run_id": "nobody"}}}, True),
    ],
    ids=[
        "goes on",
        "its tree was stopped",
        "the agent above was stopped",
        "it was stopped itself",
        "a neighbour was stopped",
        "its tree was cancelled",
        "its tree ended",
        "a circle",
        "no first run",
    ],
)
async def test_a_waiting_step_does_not_outlive_the_stop_of_its_tree(
    first: dict[str, Any], gone: bool
) -> None:
    grant = {"asked_by_run": RUN_ITEM + "step"}
    assert await run_did_not_finish(Tree(**first), "t", grant, 11) is gone


async def test_a_request_outside_a_run_and_a_call_of_the_run_itself_ask_nothing() -> (
    None
):
    runs = Runs("down")
    assert not await run_did_not_finish(runs, "t", {"asked_by_run": ""}, 10)
    with bind_run_tool_subset((), RUN):
        assert not await run_did_not_finish(runs, "t", {"asked_by_run": RUN}, 10)
        with pytest.raises(ConnectionError):
            await run_did_not_finish(runs, "t", {"asked_by_run": "item-2"}, 10)
    with pytest.raises(ConnectionError):
        await run_did_not_finish(runs, "t", {"asked_by_run": RUN}, 10)


async def _asked_in_a_run(runs: Runs) -> tuple[EgPlanStore, str]:
    client = SimpleNamespace(control_leases=FixtureLeases(), work_items=runs)
    store = EgPlanStore(
        client,
        lease_kind="fixture.plan",
        seal_key=b"x" * 32,
    )
    # The agent's own block around its tool calls keeps the run.
    with bind_run_tool_subset((), RUN), bind_run_tool_subset(()):
        binding = bind_plan(OP, PARAMS, CALLER, "g")
    return store, await store.issue(binding, PARAMS)


async def test_a_plan_of_a_finished_run_can_still_be_confirmed() -> None:
    store, plan_ref = await _asked_in_a_run(Runs("succeeded"))
    own = bind_plan(OP, PARAMS, CALLER, "g")
    assert (await store.get_console_plan(plan_ref, CALLER, "g"))[1] is None
    assert (await store.validate(plan_ref, own))[1] is None


def _told(refusal: Any) -> dict[str, Any]:
    """What the caller reads of a refusal."""
    names = {"op": "op", "request_id": "r", "registry_digest": "g"}
    return to_envelope(refusal, **names)[1]["error"]


async def test_a_plan_of_a_run_that_was_cut_off_is_neither_shown_nor_used() -> None:
    runs = Runs("running")
    store, plan_ref = await _asked_in_a_run(runs)
    own = bind_plan(OP, PARAMS, CALLER, "g")
    assert (await store.validate(plan_ref, own))[1] is None
    runs.until = int(time.time() * 1000) - 1
    for held in ("running", "failed"):
        runs.status = held
        answers: tuple[tuple[Any, Any], ...] = (
            await store.get_console_plan(plan_ref, CALLER, "g"),
            await store.validate(plan_ref, own),
            (None, await store.consume(plan_ref, own)),
        )
        for shown, refusal in answers:
            assert shown is None and refusal is not None
            told = _told(refusal)
            assert (told["code"], told["details"]) == (
                "PLAN_EXPIRED",
                {"reason": RUN_UNFINISHED, "next_step": RUN_ENDED},
            )


def _host_of(runs: Runs) -> _Host:
    host = _Host("ann")
    check: Approvals = host.check.host
    check._runs = runs
    return host


def _decided(policy: ActionPolicy) -> tuple[str, str | None]:
    said = policy.decide(_held())
    return said.decision, said.approval_id


async def _state(host: _Host, item: str) -> dict[str, Any]:
    context = person_context(host.leases, host.check.host, "ann", "operator")
    answer = await handle_approvals_get(context, {"approval_id": item}, cast(Any, None))
    return answer["item"]


@pytest.mark.parametrize("ends", ["failed", "cancelled", "dead_letter"])
async def test_an_approval_given_for_a_run_that_did_not_finish_allows_nothing(
    ends: str,
) -> None:
    runs = Runs("running")
    host = _host_of(runs)
    with bind_run_tool_subset((), RUN):
        decision, item = _decided(host.policy)
    assert decision == DECISION_QUEUE and item is not None
    await host.decide(item, "ann", "approved")
    runs.status = ends
    assert _decided(host.policy)[0] == DECISION_QUEUE
    shown = await _state(host, item)
    assert (shown["state"], shown["reason"]) == ("not_verifiable", "run_did_not_finish")


async def test_an_approval_given_for_a_finished_run_still_allows_the_action() -> None:
    runs = Runs("running")
    host = _host_of(runs)
    with bind_run_tool_subset((), RUN):
        _, item = _decided(host.policy)
    assert item is not None
    await host.decide(item, "ann", "approved")
    runs.status = "succeeded"
    assert _decided(host.policy)[0] == DECISION_ALLOW
