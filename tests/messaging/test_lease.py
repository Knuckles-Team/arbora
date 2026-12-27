"""The messaging intake lease runs on the engine's served WorkItem methods."""

from __future__ import annotations

import contextvars
import inspect
import re
import threading
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.messaging import host_ports
from arbora.messaging import lease as intake_lease
from arbora.messaging.host_ports import MessagingHostPorts


class FakeWorkItems:
    """The engine's WorkItem namespace: one owner per row, renewals by script."""

    def __init__(self, *, renew: Any = True) -> None:
        self.rows: dict[str, dict[str, Any]] = {}
        self.owner: dict[str, str] = {}
        self.deferred: list[str] = []
        self.renew_answer = renew
        self.lock = threading.Lock()

    def submit(self, request: dict[str, Any]) -> dict[str, Any]:
        assert request["context"] == {"tenant_id": "tenant-a"}
        self.rows.setdefault(
            request["work_item_id"],
            {"kind": request["kind"], "metadata": request["metadata"]},
        )
        return {"created": True}

    def get(self, *, tenant: str, work_item_id: str) -> dict[str, Any] | None:
        return self.rows.get(work_item_id)

    def claim(self, request: dict[str, Any]) -> dict[str, Any]:
        with self.lock:
            item = request["work_item_id"]
            if item in self.owner:
                return {"claimed": False, "reason": "empty"}
            self.owner[item] = request["worker_ref"]
            return {"claimed": True, "lease_epoch": 1, "fencing_token": 1}

    def renew(self, *, work_item_id: str, **_: Any) -> dict[str, Any]:
        answer = self.renew_answer
        return {"renewed": answer(work_item_id) if callable(answer) else answer}

    def defer(self, *, work_item_id: str, **_: Any) -> dict[str, Any]:
        self.deferred.append(work_item_id)
        return {"deferred": True}


def _engine(work_items: Any) -> SimpleNamespace:
    return SimpleNamespace(work_items=work_items)


@pytest.fixture(autouse=True)
def _fixed_identity(monkeypatch):
    monkeypatch.setattr(intake_lease, "_identity_digest", lambda platform: "identity")
    monkeypatch.setattr(intake_lease, "_clock", lambda: 1_000.0)
    context = {"tenant_id": "tenant-a"}
    ports = MessagingHostPorts(work_context=lambda _session, _key: context)
    monkeypatch.setattr(host_ports, "_ports", ports)


SESSION = SimpleNamespace(tenant="tenant-a")


def _lease(platform: str) -> intake_lease.IntakeLease:
    return intake_lease.IntakeLease(
        platform=platform,
        item_id=f"workitem:messaging-intake:{platform}",
        claim={
            "tenant": "tenant-a",
            "worker_ref": "w",
            "lease_epoch": 1,
            "fencing_token": 1,
        },
        lease_ttl_s=0.03,
    )


@pytest.mark.spec("ARBORA-MESSAGING-R800.1000")
def test_a_row_that_the_engine_ended_does_not_stop_the_intake():
    work_items = FakeWorkItems()
    first, second = (
        intake_lease._work_item_id("telegram", name)
        for name in ("identity", "identity:1")
    )
    held = intake_lease.acquire_intake_lease(_engine(work_items), "telegram", SESSION)
    assert held is not None and held.item_id == first
    work_items.rows[first]["status"] = "dead_letter"
    again = intake_lease.acquire_intake_lease(_engine(work_items), "telegram", SESSION)
    assert again is not None and again.item_id == second
    # Two processes still find the same row.
    assert not intake_lease.acquire_intake_lease(
        _engine(work_items), "telegram", SESSION
    )


@pytest.mark.spec("ARBORA-MESSAGING-R800.1000")
@pytest.mark.spec("ARBORA-MESSAGING-R800.1001")
def test_two_contenders_cannot_both_own_intake():
    work_items = FakeWorkItems()
    engine = _engine(work_items)
    results: list[Any] = [None, None]
    barrier = threading.Barrier(2)

    def contend(index: int) -> None:
        barrier.wait()
        results[index] = intake_lease.acquire_intake_lease(engine, "telegram", SESSION)

    threads = [threading.Thread(target=contend, args=(i,)) for i in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    owners = [result for result in results if result is not None]
    assert len(owners) == 1
    assert owners[0].claim["tenant"] == "tenant-a"
    assert len(work_items.rows) == 1


# spec: ARBORA-MESSAGING-R800.1002
@pytest.mark.parametrize(
    ("engine", "session"),
    [
        (SimpleNamespace(), SESSION),
        (_engine(FakeWorkItems()), SimpleNamespace(tenant="")),
    ],
    ids=["engine-serves-no-work-items", "session-without-tenant"],
)
def test_missing_authority_opens_no_poller(engine, session):
    assert intake_lease.acquire_intake_leases(engine, ["telegram"], session) == ()


def test_foreign_row_is_never_claimed():
    work_items = FakeWorkItems()
    item_id = intake_lease._work_item_id("telegram", "identity")
    work_items.rows[item_id] = {"kind": "other", "metadata": {}}
    with pytest.raises(intake_lease.WorkItemBackendUnavailable):
        intake_lease.acquire_intake_lease(_engine(work_items), "telegram", SESSION)
    assert work_items.owner == {}


@pytest.mark.spec("ARBORA-MESSAGING-R800.1000")
def test_lost_renewal_stops_intake_and_releases_the_lease():
    work_items = FakeWorkItems(renew=False)
    # Another owner holds the row, so the lost lease cannot be won again.
    work_items.owner["workitem:messaging-intake:telegram"] = "other"
    stop = threading.Event()

    def serve(platforms, stop_event, platform_events):
        assert stop_event.wait(timeout=2.0)

    intake_lease.run_with_intake_leases(
        _engine(work_items), (_lease("telegram"),), stop, serve
    )
    assert stop.is_set()
    assert work_items.deferred == ["workitem:messaging-intake:telegram"]


def test_one_platform_loss_leaves_the_other_serving():
    work_items = FakeWorkItems(renew=lambda item: not item.endswith("mattermost"))
    work_items.owner["workitem:messaging-intake:mattermost"] = "other"
    stop = threading.Event()

    def serve(platforms, stop_event, platform_events):
        assert platforms == ["mattermost", "telegram"]
        assert platform_events["mattermost"].wait(timeout=2.0)
        assert not platform_events["telegram"].is_set()
        assert not stop_event.is_set()
        stop_event.set()

    intake_lease.run_with_intake_leases(
        _engine(work_items), (_lease("mattermost"), _lease("telegram")), stop, serve
    )


def test_renewal_thread_keeps_the_callers_context():
    marker: contextvars.ContextVar[str] = contextvars.ContextVar("marker", default="")
    seen: list[str] = []
    renewed = threading.Event()

    def renew_answer(_item: str) -> bool:
        seen.append(marker.get())
        renewed.set()
        return True

    stop = threading.Event()

    def serve(platforms, stop_event, platform_events):
        assert renewed.wait(timeout=2.0)
        stop_event.set()

    marker.set("caller")
    intake_lease.run_with_intake_leases(
        _engine(FakeWorkItems(renew=renew_answer)), (_lease("telegram"),), stop, serve
    )
    assert seen and set(seen) == {"caller"}


_S = intake_lease.IntakeLeaseState
_E = intake_lease.IntakeLeaseEvent


# The edges the design names, written out independently of the table under test.
_EXPECTED_EDGES = [
    pytest.param(_S.HELD, _E.HEARTBEAT_OK, _S.HELD, id="held-heartbeat_ok-held"),
    pytest.param(
        _S.HELD, _E.HEARTBEAT_ERR, _S.SUSPECT, id="held-heartbeat_err-suspect"
    ),
    pytest.param(_S.SUSPECT, _E.HEARTBEAT_OK, _S.HELD, id="suspect-heartbeat_ok-held"),
    pytest.param(
        _S.SUSPECT, _E.HEARTBEAT_ERR, _S.SUSPECT, id="suspect-heartbeat_err-suspect"
    ),
    pytest.param(_S.HELD, _E.FENCE_REFUSED, _S.LOST, id="held-fence_refused-lost"),
    pytest.param(
        _S.SUSPECT, _E.FENCE_REFUSED, _S.LOST, id="suspect-fence_refused-lost"
    ),
    pytest.param(_S.HELD, _E.TTL_LAPSED, _S.LOST, id="held-ttl_lapsed-lost"),
    pytest.param(_S.SUSPECT, _E.TTL_LAPSED, _S.LOST, id="suspect-ttl_lapsed-lost"),
    pytest.param(_S.LOST, _E.REACQUIRED, _S.HELD, id="lost-reacquired-held"),
    pytest.param(_S.HELD, _E.RELEASE, _S.RELEASED, id="held-release-released"),
    pytest.param(_S.SUSPECT, _E.RELEASE, _S.RELEASED, id="suspect-release-released"),
    pytest.param(_S.LOST, _E.RELEASE, _S.RELEASED, id="lost-release-released"),
]
_LEGAL = [tuple(p.values) for p in _EXPECTED_EDGES]


@pytest.mark.spec("ARBORA-MESSAGING-R800.1003")
@pytest.mark.parametrize(("source", "event", "target"), _EXPECTED_EDGES)
def test_legal_edge(source, event, target):
    lease = _lease("telegram")
    lease.state = source
    assert intake_lease.transition(lease, event) is target
    assert lease.state is target


@pytest.mark.spec("ARBORA-MESSAGING-R800.1003")
def test_the_table_is_exactly_the_designed_edges():
    assert dict(intake_lease._LEASE_TRANSITIONS) == {(s, e): t for s, e, t in _LEGAL}
    assert len(_LEGAL) == 12


@pytest.mark.spec("ARBORA-MESSAGING-R800.1003")
def test_initial_state_terminals_and_reachability():
    assert intake_lease.INITIAL is _S.HELD
    assert _lease("telegram").state is intake_lease.INITIAL
    assert intake_lease.TERMINALS == (_S.RELEASED,)
    sources = {s for s, _ in intake_lease._LEASE_TRANSITIONS}
    # Released is absorbing; every other state has an exit.
    assert sources == set(_S) - set(intake_lease.TERMINALS)
    reached = {intake_lease.INITIAL}
    grew = True
    while grew:
        grew = False
        for (source, _), target in intake_lease._LEASE_TRANSITIONS.items():
            if source in reached and target not in reached:
                reached.add(target)
                grew = True
    assert reached == set(_S)


@pytest.mark.spec("ARBORA-MESSAGING-R800.1003")
def test_every_illegal_pair_is_refused():
    legal = set(intake_lease._LEASE_TRANSITIONS)
    illegal = [(s, e) for s in _S for e in _E if (s, e) not in legal]
    assert len(legal) == 12 and len(illegal) == 12
    for source, event in illegal:
        lease = _lease("telegram")
        lease.state = source
        with pytest.raises(intake_lease.IllegalIntakeLeaseTransition) as refused:
            intake_lease.transition(lease, event)
        assert refused.value.code == "INTAKE_LEASE_TRANSITION_ILLEGAL"
        assert refused.value.machine == "messaging_intake_lease"
        assert (refused.value.from_state, refused.value.event) == (source, event)
        assert lease.state is source
    # The failed guard: a second heartbeat error after the TTL lapsed.
    lease = _lease("telegram")
    lease.state = _S.SUSPECT
    with pytest.raises(intake_lease.IllegalIntakeLeaseTransition):
        intake_lease.transition(lease, _E.HEARTBEAT_ERR, within_ttl=False)
    assert lease.state is _S.SUSPECT


@pytest.mark.spec("ARBORA-MESSAGING-R800.1003")
def test_the_wire_values_are_unchanged():
    assert [s.value for s in _S] == ["held", "suspect", "lost", "released"]
    assert [e.value for e in _E] == [
        "heartbeat_ok", "heartbeat_err", "fence_refused",
        "ttl_lapsed", "reacquired", "release",
    ]  # fmt: skip


class _Scripted(FakeWorkItems):
    """Renewals follow a script; a lost lease can be claimed again."""

    def __init__(self, script: list[Any]) -> None:
        super().__init__()
        self.script = script

    def renew(self, *, work_item_id: str, **_: Any) -> dict[str, Any]:
        step = self.script.pop(0) if self.script else True
        if isinstance(step, Exception):
            raise step
        return {"renewed": step}

    def claim(self, request: dict[str, Any]) -> dict[str, Any]:
        return {"claimed": True, "lease_epoch": 2, "fencing_token": 2}


@pytest.mark.spec("ARBORA-MESSAGING-R800.1004")
def test_one_heartbeat_error_keeps_polling_and_a_lost_lease_reacquires(monkeypatch):
    work_items = _Scripted([RuntimeError("blip"), True, False])
    lease = _lease("telegram")
    seen: list[Any] = []
    reacquired = threading.Event()
    real = intake_lease.transition

    def recording(target, event, **kwargs):
        seen.append(event)
        result = real(target, event, **kwargs)
        if event is _E.REACQUIRED:
            reacquired.set()
        return result

    monkeypatch.setattr(intake_lease, "transition", recording)
    stop = threading.Event()
    stopped_platforms: list[bool] = []

    def serve(platforms, stop_event, platform_events):
        assert reacquired.wait(timeout=5.0)
        stopped_platforms.append(platform_events["telegram"].is_set())
        stop_event.set()

    intake_lease.run_with_intake_leases(_engine(work_items), (lease,), stop, serve)
    assert seen[:4] == [
        _E.HEARTBEAT_ERR,
        _E.HEARTBEAT_OK,
        _E.FENCE_REFUSED,
        _E.REACQUIRED,
    ]
    assert stopped_platforms == [False]
    assert lease.claim["fencing_token"] == 2


@pytest.mark.spec("ARBORA-MESSAGING-R800.1004")
def test_only_transition_writes_lease_state():
    source = inspect.getsource(intake_lease)
    writes = re.findall(r"^\s*\w+\.state\s*=[^=]", source, flags=re.M)
    in_transition = re.findall(
        r"^\s*\w+\.state\s*=[^=]",
        inspect.getsource(intake_lease.transition),
        flags=re.M,
    )
    assert len(writes) == len(in_transition) == 1
