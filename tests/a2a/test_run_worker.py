"""Arbora works on a run only as the engine's record of its submitter allows."""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from typing import Any

import pytest

from arbora import work_items
from arbora.a2a import run_worker
from arbora.a2a.event_log import EVENT_SEQ_KEY
from arbora.a2a.run_worker import RunWorker, RunWorkerRefused, lease_kept
from arbora.security.session import use_session
from tests.a2a.test_operation_bridge import session

pytestmark = pytest.mark.spec("ARBORA-OPS-R021.4.5.1.2.1")
CALLER = session(frozenset({"kg:read", "kg:write"}))
TENANT = str(CALLER.tenant)
ITEM = "workitem:orchestrator:a2a-" + "1" * 64


class Refused(Exception):
    code = "WORK_ITEM_SUBMITTER_MISMATCH"


class Engine:
    """One item: its submitter, its lease on a clock, and what was written."""

    def __init__(self, submitter: str = "bea", tenant: str = TENANT) -> None:
        self.submitter = {"principal": submitter, "tenant": tenant}
        self.now = 0.0
        self.until = 0.0
        self.due = 0.0
        self.token = 0
        self.log: list[str] = []

    def claim(self, request: dict[str, Any]) -> dict[str, Any]:
        asked = {"principal": request["expected_submitter"], "tenant": TENANT}
        if asked != self.submitter:
            raise Refused
        if self.now < self.until:
            return {"claimed": False}
        self.token += 1
        self.until = self.now + request["lease_ms"] / 1000
        self.log.append(f"claim:{request['worker_ref']}")
        return {
            "claimed": True,
            "lease_holder_ref": request["worker_ref"],
            "lease_epoch": self.token,
            "fencing_token": self.token,
            "submitter": self.submitter,
        }

    def _live(self, fields: dict[str, Any]) -> bool:
        return fields["fencing_token"] == self.token and self.now < self.until

    def renew(self, **fields: Any) -> dict[str, Any]:
        if live := self._live(fields):
            self.until = self.now + fields["lease_ms"] / 1000
        return {"renewed": live}

    def commit_result(self, **fields: Any) -> dict[str, Any]:
        self.log.append(f"commit:{fields['outcome']}")
        return {"outcome": fields["outcome"]}

    def cas_metadata(self, **_fields: Any) -> dict[str, Any]:
        self.log.append("cas")
        return {"outcome": "applied"}

    def mark_effect_started(self, **_fields: Any) -> dict[str, Any]:
        self.log.append("effect")
        return {}


def worker(engine: Engine, who: str = "bea", standing: Any = None) -> RunWorker:
    return RunWorker(
        engine,
        graph="__control__",
        tenant=TENANT,
        submitter=who,
        standing=standing or (lambda: None),
        clock=lambda: engine.now,
    )


def claimed(at: RunWorker, token: str = "w", ttl: float = 30) -> Any:
    return work_items.claim_specific(at, ITEM, token=token, lease_ttl_s=ttl)


@pytest.fixture(autouse=True)
def _as_the_caller() -> Any:
    with use_session(CALLER):
        yield


@pytest.mark.parametrize("engine", [Engine("carl"), Engine("bea", "tenant:other")])
def test_a_run_of_anyone_else_is_refused_whatever_its_metadata_says(
    engine: Engine,
) -> None:
    with pytest.raises(RunWorkerRefused, match="RUN_NOT_FOUND"):
        claimed(worker(engine))
    assert engine.log == []


def test_an_engine_that_names_no_submitter_is_refused() -> None:
    engine = Engine()
    answer = engine.claim
    engine.claim = lambda request: {**answer(request), "submitter": None}  # type: ignore[method-assign]
    with pytest.raises(RunWorkerRefused, match="RUN_NOT_FOUND"):
        claimed(worker(engine))


def test_a_run_that_another_worker_holds_is_no_refusal() -> None:
    engine = Engine()
    assert claimed(worker(engine), "first")
    assert claimed(worker(engine), "second") is None


def test_a_stale_fence_and_another_item_are_refused() -> None:
    engine = Engine()
    at = worker(engine)
    claim = claimed(at)
    for item, stale in ((ITEM, {**claim, "fencing_token": 9}), ("other", claim)):
        with pytest.raises(RunWorkerRefused, match="RUN_NOT_FOUND"):
            work_items.commit_result(at, item, stale, outcome="failed")
    assert engine.log == ["claim:w"]


def test_the_right_is_asked_again_and_a_failure_is_still_recorded() -> None:
    engine, lost = Engine(), [None]
    at = worker(engine, standing=lambda: lost[0])
    claim = claimed(at)
    lost[0] = "RIGHT_LOST"  # type: ignore[call-overload]
    with pytest.raises(RunWorkerRefused, match="RIGHT_LOST"):
        work_items.mark_effect_started(at, ITEM, claim, expected_revision=1)
    with pytest.raises(RunWorkerRefused, match="RIGHT_LOST"):
        work_items.commit_result(at, ITEM, claim, outcome="succeeded")
    work_items.commit_result(at, ITEM, claim, outcome="failed")
    assert engine.log == ["claim:w", "commit:failed"]


def test_a_claim_without_the_right_can_only_end_the_run() -> None:
    engine = Engine()
    at = worker(engine, standing=lambda: "PERSON_DISABLED")
    claim = claimed(at)
    assert at.refused == "PERSON_DISABLED"
    with pytest.raises(RunWorkerRefused, match="PERSON_DISABLED"):
        at.require_effect()
    with pytest.raises(RunWorkerRefused, match="PERSON_DISABLED"):
        work_items.commit_result(at, ITEM, claim, outcome="succeeded")
    work_items.commit_result(at, ITEM, claim, outcome="failed")
    assert engine.log == ["claim:w", "commit:failed"]


def test_a_right_that_comes_back_does_not_revive_a_refused_run() -> None:
    lost = ["RIGHT_LOST"]
    at = worker(Engine(), standing=lambda: lost[0])
    claimed(at)
    lost[0] = None  # type: ignore[call-overload]
    with pytest.raises(RunWorkerRefused, match="RIGHT_LOST"):
        at.require_effect()


@pytest.mark.parametrize(
    ("submitter", "status", "written"),
    [
        ("bea", "ready", True),
        ("bea", "submitted", True),
        ("bea", "running", False),
        ("carl", "ready", False),
        (None, "ready", False),
    ],
)
def test_the_reason_goes_only_onto_a_waiting_run_of_the_submitter(
    submitter: str | None, status: str, written: bool
) -> None:
    writes: list[dict[str, Any]] = []
    row = {"status": status, "metadata": {"a2a_owner_ref": "a"}}
    if submitter:
        row["submitter"] = {"principal": submitter, "tenant": TENANT}

    class Door:
        def get(self, **_asked: Any) -> dict[str, Any]:
            return row

        def cas_metadata(self, **fields: Any) -> dict[str, Any]:
            writes.append(fields)
            return {"outcome": "applied"}

    at = worker(Door())  # type: ignore[arg-type]
    assert at.mark_unclaimed(ITEM, "RUN_CLAIM_REFUSED") is written
    assert [w["set_metadata"] for w in writes] == (
        [{"a2a_owner_ref": "a", "a2a_failure": "RUN_CLAIM_REFUSED"}] if written else []
    )
    with pytest.raises(RunWorkerRefused, match="RUN_RECORD_PROTECTED"):
        at.mark_unclaimed(ITEM, "free text of somebody")


@pytest.mark.parametrize(
    "key", ["a2a_owner_ref", "a2a_principal_ref", "delegation_id", "a2a_route", "new"]
)
def test_the_record_of_who_and_what_can_not_be_changed(key: str) -> None:
    engine = Engine()
    at = worker(engine)
    claim = claimed(at)
    item = {
        "work_item_id": ITEM,
        "status": "leased",
        "metadata": {"a2a_owner_ref": "a"},
    }
    moved = {**item["metadata"], EVENT_SEQ_KEY: 2}  # type: ignore[dict-item]
    assert work_items.cas_work_item_metadata(at, item, metadata=moved, claim=claim)
    with pytest.raises(RunWorkerRefused, match="RUN_RECORD_PROTECTED"):
        work_items.cas_work_item_metadata(
            at, item, metadata={**moved, key: "other"}, claim=claim
        )
    with pytest.raises(RunWorkerRefused, match="RUN_NOT_FOUND"):
        work_items.cas_work_item_metadata(at, item, metadata=moved)


async def _run(engine: Engine, name: str, steps: int, *, renewed: bool) -> str:
    """A run of ``steps`` effects of 15 s each under a lease of 30 s."""
    at = worker(engine)
    claim = claimed(at, name)
    if claim is None:
        return "held"

    async def sleep(seconds: float) -> None:
        engine.due = engine.now + seconds
        while engine.now < engine.due:
            await asyncio.sleep(0)

    def renew() -> None:
        if not renewed:
            raise ConnectionError
        work_items.heartbeat(at, ITEM, claim, lease_ttl_s=30)

    engine.due = engine.now + 10
    async with lease_kept(at, renew, lease_s=30, sleep=sleep):
        for step in range(steps):
            at.require_effect()
            engine.log.append(f"{name}:{step}")
            for _ in range(15):
                engine.now += 1
                await asyncio.sleep(0)
                # The clock stands still while a renewal is due, so no host load decides.
                while engine.now >= engine.due:
                    await asyncio.sleep(0)
    work_items.commit_result(at, ITEM, claim, outcome="succeeded")
    return "done"


@pytest.mark.parametrize(
    ("fails", "failed", "kept"),
    [(1, ConnectionError, True), (2, ConnectionError, False), (1, None, False)],
)
async def test_one_lost_renewal_ends_no_run(
    fails: int, failed: type[Exception] | None, kept: bool
) -> None:
    """A second one in a row does, before the lease ends; so does a refusal at once."""
    asked: list[int] = []
    renewed = asyncio.Event()

    def renew() -> None:
        asked.append(1)
        if len(asked) <= fails:
            raise failed() if failed else RunWorkerRefused("RUN_TAKEN_OVER")

    async def sleep(_seconds: float) -> None:
        await asyncio.sleep(0)
        if len(asked) > fails:
            renewed.set()

    async def body() -> None:
        async with lease_kept(None, renew, lease_s=30, sleep=sleep):
            await asyncio.wait_for(renewed.wait(), 10)

    if kept:
        await body()
    else:
        with pytest.raises(RunWorkerRefused, match="RUN_TAKEN_OVER"):
            await body()
        assert len(asked) == fails


async def _kept_until(renewed: asyncio.Event, renew: Any, lease_s: float) -> None:
    async with lease_kept(None, renew, lease_s=lease_s):
        await asyncio.wait_for(renewed.wait(), 10)


@pytest.mark.spec("ARBORA-A2A-R001.11")
async def test_a_hold_is_renewed_while_all_other_threads_wait() -> None:
    loop, renewed, go_on = asyncio.get_running_loop(), asyncio.Event(), Event()
    loop.set_default_executor(ThreadPoolExecutor(2))
    others = [asyncio.create_task(asyncio.to_thread(go_on.wait, 20)) for _ in range(4)]
    await asyncio.sleep(0)
    try:
        await _kept_until(
            renewed, lambda: loop.call_soon_threadsafe(renewed.set), lease_s=0.3
        )
    finally:
        go_on.set()
        await asyncio.gather(*others)


@pytest.mark.spec("ARBORA-A2A-R001.11")
async def test_a_renewal_that_never_answers_ends_no_run() -> None:
    loop, renewed, go_on = asyncio.get_running_loop(), asyncio.Event(), Event()
    asked: list[int] = []

    def renew() -> None:
        asked.append(1)
        if len(asked) == 1:
            go_on.wait(20)
        else:
            loop.call_soon_threadsafe(renewed.set)

    try:
        await _kept_until(renewed, renew, lease_s=0.6)
    finally:
        go_on.set()
    assert len(asked) == 2


async def test_a_run_longer_than_its_lease_keeps_it_and_nobody_takes_it_over() -> None:
    engine = Engine()
    run = asyncio.create_task(_run(engine, "first", 6, renewed=True))
    others = []
    while not engine.log:
        await asyncio.sleep(0)
    while not run.done():
        others.append(claimed(worker(engine), "second"))
        await asyncio.sleep(0)
    assert await run == "done"
    assert engine.now > 60 and len(others) > 3
    assert [entry for entry in engine.log if entry.startswith("claim")] == [
        "claim:first"
    ]


async def test_a_run_whose_renewals_fail_stops_before_its_lease_ends() -> None:
    engine = Engine()
    with pytest.raises(RunWorkerRefused, match="RUN_TAKEN_OVER"):
        await _run(engine, "first", 6, renewed=False)
    effects = [entry for entry in engine.log if entry.startswith("first:")]
    engine.now = engine.until
    assert claimed(worker(engine), "second")
    # The second effect began while the lease held; none followed the second failure.
    assert effects == ["first:0", "first:1"]
    assert "commit:succeeded" not in engine.log


def test_the_lease_is_renewed_before_half_of_it_is_gone() -> None:
    assert run_worker._RENEW_PART == 3


class Coded(RuntimeError):
    code = ""


def written(claim: Any, **other: Any) -> dict[str, Any]:
    """A checkpoint or a plan under ``claim``; a plan names no item."""
    fence = {name: claim[name] for name in ("lease_epoch", "fencing_token")}
    mine = {"tenant": TENANT, "worker_id": claim["lease_holder_ref"], **fence}
    return {**mine, "idempotency_key": "one", **other}


@pytest.mark.spec("ARBORA-A2A-R001.2")
def test_only_the_holder_of_the_live_lease_writes_the_record_of_a_run() -> None:
    engine, process = Engine(), object()
    at = RunWorker(
        engine,
        graph="__control__",
        tenant=TENANT,
        submitter="bea",
        standing=lambda: None,
        records=process,
        clock=lambda: engine.now,
    )
    sent: list[Any] = []

    async def send(client: Any, params: Any, graph: str, **key: Any) -> str:
        sent.append((client, params["request"], graph, key))
        return "kept"

    claim = claimed(at)
    request = written(claim)
    assert asyncio.run(at.record(send, request)) == "kept"
    assert sent == [(process, request, "__control__", {"idempotency_key": "one"})]
    for foreign in (
        written(claim, tenant="other"),
        written(claim, work_item_id="other"),
        written(claim, fencing_token=99),
    ):
        with pytest.raises(RunWorkerRefused, match="RUN_NOT_FOUND"):
            asyncio.run(at.record(send, foreign))
    engine.now = 31
    with pytest.raises(RunWorkerRefused, match="RUN_TAKEN_OVER"):
        asyncio.run(at.record(send, request))
    assert len(sent) == 1


@pytest.mark.spec("ARBORA-A2A-R001.2")
@pytest.mark.parametrize(
    ("code", "over"),
    [
        ("LEASE_HELD_BY_ANOTHER", True),
        ("CHECKPOINT_FENCE_STALE", True),
        ("CONFLICT", True),
        ("UNAVAILABLE", False),
    ],
)
def test_a_worker_whose_record_the_engine_refuses_causes_no_later_effect(
    code: str, over: bool
) -> None:
    engine = Engine()
    at = worker(engine)
    request = written(claimed(at))

    failed = Coded(code)
    failed.code = code

    async def send(*_args: Any, **_key: Any) -> None:
        raise failed

    with pytest.raises(RunWorkerRefused if over else Coded):
        asyncio.run(at.record(send, request))
    if over:
        with pytest.raises(RunWorkerRefused, match="RUN_TAKEN_OVER"):
            at.require_effect()
    else:
        at.require_effect()
