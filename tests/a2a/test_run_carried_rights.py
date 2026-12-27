"""What a run may do at the engine is what its delegation names (ARBORA-A2A-R001.2.2.5)."""

from __future__ import annotations

import time
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest
from medulla.generated import models

from arbora.a2a.run_delegation import (
    EngineRunDelegations,
    carried_scopes,
    delegation_of_start,
    granted_scopes,
    needed_scopes,
    passed_on,
)
from arbora.a2a.run_session import owner_session, working_session
from arbora.a2a.run_worker import RunWorkerRefused, refusal_text
from arbora.core.a2a_errors import A2ADelegationUnavailable
from arbora.security.run_carried import CARRIED, NOT_CARRIED, carried
from arbora.security.scope_registry import scope_classes
from tests.a2a._agent_run_delegation import DelegationStore
from tests.a2a.test_operation_bridge import session

pytestmark = pytest.mark.spec("ARBORA-A2A-R001.2.2.5")
TASK = "0" * 32
READER = frozenset({"kg:read", "work:write", "work:submit"})
ADMINISTRATOR = frozenset(
    {
        "kg:write",
        "source:read",
        "fleet:control",
        "approvals:decide",
        "finance:approve-live-order",
        "identity:delegate",
        "webhook:manage",
        "skills:review",
        "marking:hr",
    }
)


@pytest.fixture(autouse=True)
def _own_delegation(monkeypatch: pytest.MonkeyPatch) -> None:
    """The engine that lets a person's own request name the delegation of a run."""
    fields = {**models.DelegationRecord.model_fields, "agent": object()}
    double = type("DelegationRecord", (), {"model_fields": fields})
    monkeypatch.setattr(models, "DelegationRecord", double)


async def _nobody(_person: str) -> frozenset[str]:
    return frozenset()


async def _admit(store: DelegationStore, starter: Any, task: str = TASK) -> Any:
    """The delegation of a run that ``starter`` starts, as the engine then holds it."""
    giver = passed_on(starter)
    await EngineRunDelegations(store.send, read=store.read).record(
        tenant="t",
        principal="person:one",
        task_id=task,
        run_id=task,
        operations=needed_scopes(giver),
        carried=carried_scopes(giver),
        within=granted_scopes(giver),
        ends_at=int(time.time()) + 600,
        agent="helper",
    )
    return await delegation_of_start(store.read, tenant="t", task_id=task)


def _works(starter: Any, delegation: Any) -> Any:
    ends_at = int(time.time()) + 600
    return working_session(
        starter, run_id=TASK, ends_at=ends_at, rights_of=_nobody, delegation=delegation
    )


def _claims(own: Any) -> dict[str, Any]:
    return dict(own.engine_verified_context())


def test_each_right_that_the_engine_serves_is_declared_one_way() -> None:
    served = frozenset(scope_classes())
    assert CARRIED.isdisjoint(NOT_CARRIED)
    assert served - CARRIED - NOT_CARRIED == frozenset(), "decide about these rights"
    assert (CARRIED | NOT_CARRIED) - served == frozenset(), (
        "the engine has no such right"
    )


def test_no_right_that_administers_decides_or_pays_is_carried() -> None:
    classes = scope_classes()
    assert not {name for name in CARRIED if classes[name] in ("admin", "approver")}
    endings = (":admin", ":control", ":shared:write")
    starts = ("admin:", "security:", "observe:", "identity:", "rbac:")
    # The one of its prefix that only reads where the parts of a cluster are.
    assert {
        name for name in CARRIED if name.startswith(starts) or name.endswith(endings)
    } == {"admin:cluster-read"}


def test_a_right_that_nobody_declared_is_not_carried() -> None:
    assert carried({"source:read", "brand:new"}) == {"source:read"}


async def test_the_engine_gets_the_rights_of_the_delegation_and_its_id() -> None:
    store, starter = DelegationStore(), session(ADMINISTRATOR)
    claims = _claims(_works(starter, await _admit(store, starter)))
    assert claims["delegation_id"] == f"a2a-run:{TASK}"
    # A marking is the person's own and no right of a delegation.
    assert claims["scopes"] == ["kg:read", "kg:write", "marking:hr", "source:read"]
    assert store.records[f"a2a-run:{TASK}"]["agent"] == "helper"
    # Outside of the run the person keeps every right, and names no run.
    outside = _claims(starter)
    assert "delegation_id" not in outside
    assert set(outside["scopes"]) == ADMINISTRATOR


async def test_a_run_gives_a_helper_no_more_than_it_has() -> None:
    store, starter = DelegationStore(), session(READER | {"source:read"})
    parent = _works(starter, await _admit(store, starter))
    # Whatever the session of the person says besides, the run hands on its own rights.
    parent = replace(parent, scopes=ADMINISTRATOR | READER)
    helper = _works(parent, await _admit(store, parent, "1" * 32))
    assert set(_claims(helper)["scopes"]) == {*READER, "source:read", "marking:hr"}
    assert helper.run_operations <= parent.run_operations


async def test_a_run_with_few_rights_starts_no_helper_that_needs_more() -> None:
    store, starter = DelegationStore(), session(ADMINISTRATOR)
    parent = replace(
        _works(starter, await _admit(store, starter)),
        run_operations=frozenset({"kg:read"}),
    )
    with pytest.raises(A2ADelegationUnavailable) as refused:
        await _admit(store, parent, "1" * 32)
    assert refused.value.scopes == ("work:submit", "work:write")
    assert len(store.records) == 1


async def test_a_right_that_the_person_lost_since_is_not_handed_on() -> None:
    """The engine takes no record with a right that the person does not hold now."""

    class Refused(Exception):
        code = "IDENTITY_DELEGATION_EXCEEDS_GRANTS"

    class Engine(DelegationStore):
        held = READER | {"kg:write", "source:read"}

        async def send(self, op: Any) -> Any:
            if not self.held.issuperset(op["request"]["record"]["operations"]):
                raise Refused
            return await super().send(op)

    store, starter = Engine(), session(READER | {"source:read"})
    parent = _works(starter, await _admit(store, starter))
    store.held = READER
    helper = await _admit(store, parent, "1" * 32)
    assert set(helper.operations) == READER
    store.held = frozenset({"kg:read"})
    with pytest.raises(A2ADelegationUnavailable):
        await _admit(store, parent, "2" * 32)


@pytest.mark.parametrize(
    "fault", ["no reader", "no record", "another run", "no answer"]
)
async def test_a_run_without_its_delegation_does_not_begin(fault: str) -> None:
    store = DelegationStore()
    await _admit(store, session(READER))
    if fault == "another run":
        store.records[f"a2a-run:{TASK}"]["run_id"] = "other"
    if fault == "no record":
        store.records.clear()

    async def silent(_delegation: str) -> Any:
        raise RuntimeError("no answer")

    read = {"no reader": None, "no answer": silent}.get(fault, store.read)
    with pytest.raises(RunWorkerRefused) as refused:
        await delegation_of_start(read, tenant="t", task_id=TASK)  # type: ignore[arg-type]
    assert refused.value.reason == "DELEGATION_INVALID"
    assert "was not started" in refusal_text("DELEGATION_INVALID", worked=False)


async def test_a_run_that_is_taken_up_again_gets_no_wider_rights() -> None:
    store, starter = DelegationStore(), session(ADMINISTRATOR)
    delegation = await _admit(store, starter)
    # The person got a right since, and lost another one.
    person = SimpleNamespace(
        scopes=frozenset({"kg:read", "kg:write", "kg:admin", "query:sql"}),
        roles=(),
        groups=(),
    )
    ends_at = int(time.time()) + 600
    again = owner_session(
        starter, delegation, person, run_id=TASK, ends_at=ends_at, rights_of=_nobody
    )
    assert _claims(again)["scopes"] == ["kg:read", "kg:write"]
    assert _claims(again)["delegation_id"] == f"a2a-run:{TASK}"


async def test_an_engine_without_the_delegation_of_a_person_gets_none(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    double = type("DelegationRecord", (), {"model_fields": {"run_id": object()}})
    monkeypatch.setattr(models, "DelegationRecord", double)
    store, starter = DelegationStore(), session(ADMINISTRATOR)
    delegation = await _admit(store, starter)
    assert set(delegation.operations) == {"kg:read", "kg:write"}
    assert "agent" not in store.records[f"a2a-run:{TASK}"]
    held = frozenset(delegation.operations)
    person = SimpleNamespace(scopes=held, roles=(), groups=())
    again = owner_session(
        starter, delegation, person, run_id=TASK, ends_at=9**10, rights_of=_nobody
    )
    assert "delegation_id" not in _claims(again)


@pytest.mark.parametrize(
    ("agent", "kept"),
    [
        ("arbora", "arbora"),
        ("agent:one", "agent:one"),
        ("server/helper", "server:2f:helper"),
        ("server:2f:helper", "server:3a:2f:3a:helper"),
        ("My_Agent", ":4d:y_:41:gent"),
    ],
)
async def test_the_agent_of_a_connector_gets_a_delegation(
    agent: str, kept: str
) -> None:
    """The engine takes few characters in the name, and no two agents share one."""
    store = DelegationStore()
    await EngineRunDelegations(store.send, read=store.read).record(
        tenant="t",
        principal="person:one",
        task_id=TASK,
        run_id=TASK,
        operations=["kg:read"],
        ends_at=int(time.time()) + 600,
        agent=agent,
    )
    [record] = store.records.values()
    assert record["agent"] == kept
