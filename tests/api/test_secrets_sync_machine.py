"""The secrets.sync run and key machines: every edge, every illegal pair (ARBORA-FLEET-R129.1)."""

from __future__ import annotations

import itertools
import json

import pytest

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.invoke.plan import PlanState
from arbora.api.ops import secrets_sync as m
from tests.api import _secret_store_declared as store

pytestmark = pytest.mark.spec("ARBORA-FLEET-R129.1")

OP = next(op for op in m.operations() if op.id == m.OP_ID)
ALL_GUARDS = frozenset(
    {"lease_consumed", "no_key_failed", "value_supplied", "still_absent"}
)
STATES = {m.RUN: m.RunState, m.KEY: m.KeyState}
EVENTS = {m.RUN: m.RunEvent, m.KEY: m.KeyEvent}


@pytest.mark.parametrize(
    ("edge", "target"),
    list(m.EDGES.items()),
    ids=lambda v: "-".join(map(str, v)) if isinstance(v, tuple) else str(v),
)
def test_legal_edge(edge: tuple[str, str, str], target: str) -> None:
    machine, state, event = edge
    assert m.transition(machine, state, event, ALL_GUARDS) == target


@pytest.mark.parametrize("edge", sorted(m.GUARDS), ids=lambda e: "-".join(map(str, e)))
def test_a_guarded_edge_without_every_guard_is_refused(
    edge: tuple[str, str, str],
) -> None:
    machine, state, event = edge
    needed = m.GUARDS[edge]
    assert m.transition(machine, state, event, needed) == m.EDGES[edge]
    for missing in needed:
        with pytest.raises(m.SecretsSyncTransitionIllegal) as refused:
            m.transition(machine, state, event, needed - {missing})
        assert refused.value.from_state == state and refused.value.event == event


def test_every_illegal_pair_is_refused() -> None:
    for machine in (m.RUN, m.KEY):
        for state, event in itertools.product(STATES[machine], EVENTS[machine]):
            if (machine, state, event) in m.EDGES:
                continue
            with pytest.raises(m.SecretsSyncTransitionIllegal) as refused:
                m.transition(machine, state, event, ALL_GUARDS)
            assert refused.value.code == "SECRETS_SYNC_TRANSITION_ILLEGAL"
            assert refused.value.machine == machine
            assert refused.value.from_state == str(state)
            assert refused.value.event == str(event)


def test_a_terminal_state_has_no_outgoing_edge() -> None:
    from_states = {(machine, state) for machine, state, _ in m.EDGES}
    for run_state in m.RUN_TERMINALS:
        assert (m.RUN, run_state) not in from_states
    for key_state in m.KEY_TERMINALS:
        assert (m.KEY, key_state) not in from_states


def _run(fake: store.FakeStore, keys: list[str], values: dict[str, str], monkeypatch):
    import asyncio

    monkeypatch.setattr(m, "call_capability", fake.call)
    params = {"service": "web", "env_keys": keys, "values": values}
    return asyncio.run(m.handle_secrets_sync(store.run_context(), params, OP))


def test_a_value_stored_after_the_first_read_is_kept(monkeypatch) -> None:
    """A writer stores the key between arbora's first read and its write: the re-read finds it."""
    fake = store.FakeStore()
    real = fake.call
    state = {"reads": 0}

    async def racing(context, capability, arguments):
        if capability == "secrets.get":
            state["reads"] += 1
            if state["reads"] == 2:
                fake.held[arguments["key"]] = "theirs"
        return await real(context, capability, arguments)

    fake.call = racing  # type: ignore[method-assign]
    result = _run(fake, ["K"], {"K": "ours"}, monkeypatch)
    assert fake.held["web/K"] == "theirs" and fake.creates == []
    assert result["present"] == ["K"] and result["written"] == []


def test_a_value_stored_between_the_re_read_and_the_write_is_kept_by_the_store(
    monkeypatch,
) -> None:
    """The create is refused by the store itself when the key appeared after the re-read."""
    fake = store.FakeStore(
        before_create=lambda s, path: s.held.__setitem__(path, "theirs")
    )
    result = _run(fake, ["K"], {"K": "ours"}, monkeypatch)
    assert fake.held["web/K"] == "theirs" and fake.creates == []
    assert result["present"] == ["K"] and result["written"] == []


def test_a_failed_key_stops_the_run_before_the_next_write(monkeypatch) -> None:
    import asyncio

    fake = store.FakeStore(fail_reads_for={"web/A"})
    monkeypatch.setattr(m, "call_capability", fake.call)
    params = {"service": "web", "env_keys": ["A", "B"], "values": {"A": "x", "B": "y"}}
    with pytest.raises(OperationRefused) as refused:
        asyncio.run(m.handle_secrets_sync(store.run_context(), params, OP))
    assert refused.value.code == "UNAVAILABLE"
    assert fake.creates == [] and fake.reads == ["web/A"]
    assert refused.value.details["outcomes"] == {"A": "failed"}


def test_a_refused_write_aborts_the_run_and_later_keys_are_untouched(
    monkeypatch,
) -> None:
    import asyncio

    fake = store.FakeStore(refuse_creates=True)
    monkeypatch.setattr(m, "call_capability", fake.call)
    params = {"service": "web", "env_keys": ["A", "B"], "values": {"A": "x", "B": "y"}}
    with pytest.raises(OperationRefused) as refused:
        asyncio.run(m.handle_secrets_sync(store.run_context(), params, OP))
    assert fake.creates == [] and "web/B" not in fake.reads
    assert refused.value.details["outcomes"] == {"A": "failed"}


def test_the_lists_come_from_the_per_key_outcomes_and_carry_no_value(
    monkeypatch,
) -> None:
    fake = store.FakeStore({"web/P": "stored-secret"})
    result = _run(fake, ["P", "W", "M"], {"W": "fresh-secret"}, monkeypatch)
    assert (result["present"], result["written"], result["missing"]) == (
        ["P"],
        ["W"],
        ["M"],
    )
    text = json.dumps(result)
    assert "stored-secret" not in text and "fresh-secret" not in text


def test_the_run_record_walks_previewed_running_done() -> None:
    run = m.SyncRun(m.RunState.PREVIEWED, {})
    run.fire(m.RunEvent.CONFIRM, frozenset({"lease_consumed"}))
    assert run.state is m.RunState.RUNNING
    run.fire(m.RunEvent.FINISH, frozenset({"no_key_failed"}))
    assert run.state is m.RunState.DONE
    with pytest.raises(m.SecretsSyncTransitionIllegal):
        run.fire(m.RunEvent.ABORT)


def test_the_run_cannot_finish_with_a_failed_key() -> None:
    run = m.SyncRun(m.RunState.RUNNING, {"A": m.KeyState.FAILED})
    with pytest.raises(m.SecretsSyncTransitionIllegal):
        run.fire(m.RunEvent.FINISH, frozenset())
    run.fire(m.RunEvent.ABORT)
    assert run.state is m.RunState.ABORTED


def _sync(monkeypatch, context, fake: store.FakeStore, keys=("K",), values=None):
    import asyncio

    monkeypatch.setattr(m, "call_capability", fake.call)
    params = {"service": "web", "env_keys": list(keys), "values": values or {}}
    return asyncio.run(m.handle_secrets_sync(context, params, OP))


@pytest.mark.parametrize("state", [s for s in PlanState if s is not PlanState.CONSUMED])
def test_the_guard_lease_consumed_is_read_from_the_lease_and_fails_for_any_other_state(
    monkeypatch, state
) -> None:
    """A lease that is not consumed holds no guard: the run is refused and nothing is read."""
    fake = store.FakeStore()
    with pytest.raises(OperationRefused) as refused:
        _sync(monkeypatch, store.run_context(state=state), fake, values={"K": "v"})
    assert refused.value.code == "PLAN_NOT_CONSUMED"
    assert fake.reads == [] and fake.creates == []


def test_no_lease_at_all_is_refused_the_same_way(monkeypatch) -> None:
    from types import SimpleNamespace

    fake = store.FakeStore()
    with pytest.raises(OperationRefused) as refused:
        _sync(monkeypatch, SimpleNamespace(plan_lease=None), fake)
    assert refused.value.code == "PLAN_NOT_CONSUMED" and fake.reads == []


def test_a_consumed_lease_runs_and_the_result_names_the_run_id(monkeypatch) -> None:
    context = store.run_context(lease_id="plan-7")
    result = _sync(monkeypatch, context, store.FakeStore(), values={"K": "v"})
    assert result["run_id"] == "plan-7" and result["state"] == "done"


def test_the_run_record_is_stored_as_data_and_read_back_by_run_id(monkeypatch) -> None:
    import asyncio

    journal = store.FakeJournal()
    context = store.run_context(lease_id="plan-9", journal=journal)
    _sync(
        monkeypatch,
        context,
        store.FakeStore({"web/KEPT": "x"}),
        keys=("KEPT", "NEW", "GONE"),
        values={"NEW": "secret-value"},
    )
    record = asyncio.run(m.handle_secrets_sync_run(context, {"run_id": "plan-9"}, OP))
    assert record == {
        "run_id": "plan-9",
        "service": "web",
        "state": "done",
        "lease": {"id": "plan-9", "state": "consumed"},
        "keys": {"KEPT": "present", "NEW": "written", "GONE": "missing"},
    }
    assert "secret-value" not in str(journal.rows)


def test_an_aborted_run_is_stored_too_and_an_unknown_run_id_is_refused(
    monkeypatch,
) -> None:
    import asyncio

    journal = store.FakeJournal()
    context = store.run_context(lease_id="plan-3", journal=journal)
    fake = store.FakeStore(fail_reads_for={"web/A"})
    with pytest.raises(OperationRefused):
        _sync(monkeypatch, context, fake, keys=("A", "B"), values={"A": "x"})
    stored = asyncio.run(m.handle_secrets_sync_run(context, {"run_id": "plan-3"}, OP))
    assert stored["state"] == "aborted" and stored["keys"] == {"A": "failed"}
    with pytest.raises(OperationRefused) as unknown:
        asyncio.run(m.handle_secrets_sync_run(context, {"run_id": "nope"}, OP))
    assert unknown.value.code == "NOT_FOUND"


def test_a_run_record_is_not_readable_by_another_tenant(monkeypatch) -> None:
    import asyncio

    journal = store.FakeJournal()
    mine = store.run_context(lease_id="plan-1", journal=journal, tenant="t1")
    _sync(monkeypatch, mine, store.FakeStore())
    other = store.run_context(journal=journal, tenant="t2")
    with pytest.raises(OperationRefused) as refused:
        asyncio.run(m.handle_secrets_sync_run(other, {"run_id": "plan-1"}, OP))
    assert refused.value.code == "NOT_FOUND"


def test_the_key_guards_are_derived_from_the_call_not_constant(monkeypatch) -> None:
    """A write needs a supplied value and a re-read that answered absent: neither is assumed."""
    fake = store.FakeStore()
    result = _sync(monkeypatch, store.run_context(), fake, values={})
    assert result["missing"] == ["K"] and fake.creates == []
