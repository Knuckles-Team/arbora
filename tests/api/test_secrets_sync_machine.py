"""The secrets.sync run and key machines: every edge, every illegal pair (ARBORA-FLEET-R129.1)."""

from __future__ import annotations

import itertools
import json
from types import SimpleNamespace

import pytest

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import secrets_sync as m
from tests.api import _secret_store_declared as store

pytestmark = pytest.mark.spec("ARBORA-FLEET-R129.1")

OP = m.operations()[0]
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
    return asyncio.run(m.handle_secrets_sync(SimpleNamespace(), params, OP))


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
        asyncio.run(m.handle_secrets_sync(SimpleNamespace(), params, OP))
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
        asyncio.run(m.handle_secrets_sync(SimpleNamespace(), params, OP))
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
