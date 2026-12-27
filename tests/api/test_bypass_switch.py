"""Who can switch the bypass on, see it and end it, through the pipeline (R918.29.1, .29.2)."""

from __future__ import annotations

import asyncio
import time
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from test_bypass_approvals import BOTH, Mode, _session

from arbora.api.invoke.steps import PlanConfirmation
from arbora.api.ops.bypass import BypassState
from arbora.api.registry import Surface
from arbora.run_origin import agent_run
from arbora.security.actor_context import SessionUse
from tests.access.bypass_support import allow, forbid, switched_on

ED, EVA, NAME = "person:ed", "person:eva", "approvals.bypass"
RIGHTS = frozenset({"identity:self", "approvals:decide"})


class _Sessions:
    """Each person has the sessions that are named after them."""

    async def has(self, session: Any, session_id: str) -> bool:
        return session_id.startswith(str(session.actor.actor_id))


@pytest.fixture
def mode(tmp_path: Path) -> Any:
    people = {EVA: ("editors", "operator")}
    # There is another operator, and arbora seeds no rule for the switch.
    rules = dict(BOTH)
    made = Mode(tmp_path / "bypass", rules, people=people, own_sessions=_Sessions())
    now = int(time.time() * 1000)
    made.host.leases.clock.now = now
    allow(made.folder, now, ED, EVA)
    _as(made)
    yield made
    forbid(made.folder)


def _as(mode: Mode, person: str = ED, **facts: Any) -> None:
    use = {k: facts.pop(k) for k in tuple(facts) if k in {"used_by", "delegated"}}
    mode.as_session(_session(actor_id=person, **use))
    mode.host.asker |= {"effective_scopes": RIGHTS, "client": "web", **facts}
    mode.host.asker |= {
        "principal_kind": "human",
        "own_request": True,
        "engine_claims": {
            "roles": ["operator"],
            "principal": person,
            "tenant": "tenant:one",
            "scopes": sorted(RIGHTS),
            "policy_version": "revision:one",
            "delegation": facts.get("delegated", False),
        },
        **facts,
    }


def _ask(mode: Mode, word: str, surface: Surface = Surface.MCP, **options: Any) -> Any:
    params = options.pop("params", {})
    return mode.host.ask(f"{NAME}.{word}", params, surface=surface, **options)


def _at_the_page(mode: Mode, params: dict[str, Any], person: str = ED) -> Any:
    """The whole way: a client asks, the person signs in again and confirms."""
    _as(mode, person)
    asked = _ask(mode, "on", params=params, idempotency_key=f"k{time.time_ns()}")
    assert asked.code == "STEP_UP_REQUIRED", asked
    ref = asked.details["plan_ref"]
    assert asked.details["console_url"] == f"/console/confirm/{ref}"
    proof = PlanConfirmation(ref, int(time.time() * 1000))
    _as(mode, person, confirmation=proof)
    done = _ask(mode, "on", Surface.CONSOLE, params=params, plan_ref=ref)
    _as(mode, person)
    return done


def _state(mode: Mode, person: str = ED) -> dict[str, Any]:
    _as(mode, person)
    seen = _ask(mode, "get")
    assert seen.code == "OK", seen
    return BypassState.model_validate(seen.value).model_dump()


@pytest.mark.spec("ARBORA-OPS-R918.29.1")
def test_only_the_page_completes_the_switch(mode: Mode) -> None:
    asked = _ask(mode, "on", idempotency_key="k1")
    assert asked.code == "STEP_UP_REQUIRED"
    ref = asked.details["plan_ref"]
    for door in (Surface.MCP, Surface.HTTP, Surface.A2A):
        assert _ask(mode, "on", door, plan_ref=ref).code != "OK"
    proof = PlanConfirmation(ref, int(time.time() * 1000))
    # A proof does not travel: over another door and for another plan it is worth nothing.
    _as(mode, confirmation=proof)
    assert _ask(mode, "on", Surface.HTTP, plan_ref=ref).code != "OK"
    _as(mode, confirmation=PlanConfirmation("plan:other", proof.at_ms))
    assert _ask(mode, "on", Surface.CONSOLE, plan_ref=ref).code != "OK"
    assert _state(mode)["on"] is False
    assert _at_the_page(mode, {}).code == "OK"
    assert _state(mode)["on"] is True


@pytest.mark.spec("ARBORA-OPS-R918.29.1")
@pytest.mark.parametrize(
    "facts",
    [
        {"used_by": SessionUse.RUN, "own_request": False},
        {"delegated": True},
        {"principal_kind": "service"},
        {"principal_kind": "agent"},
    ],
)
def test_no_run_and_no_program_switches_it_on(mode: Mode, facts: Any) -> None:
    """Also with the proof of the person in the hand."""
    asked = _ask(mode, "on", idempotency_key="k1")
    ref = asked.details["plan_ref"]
    proof = PlanConfirmation(ref, int(time.time() * 1000))
    _as(mode, **facts, confirmation=proof)
    mode.host.asker |= {k: v for k, v in facts.items() if k != "used_by"}
    with agent_run():
        for door in Surface:
            assert _ask(mode, "on", door, plan_ref=ref).code != "OK"
    assert _state(mode)["on"] is False


@pytest.mark.spec("ARBORA-OPS-R918.29.1")
def test_a_session_of_somebody_else_is_not_found(mode: Mode) -> None:
    refused = _at_the_page(mode, {"session": f"{EVA}/s1"})
    assert refused.code == "NOT_FOUND"
    assert _state(mode)["on"] is False
    assert _at_the_page(mode, {"session": f"{ED}/s1", "minutes": 5}).code == "OK"
    [one] = _state(mode)["switches"]
    assert one["session"] == f"{ED}/s1"
    assert one["until_ms"] - one["since_ms"] == 5 * 60_000


@pytest.mark.spec("ARBORA-OPS-R918.29.1")
def test_whom_the_host_does_not_allow_switches_nothing_on(mode: Mode) -> None:
    allow(mode.folder, mode.host.leases.clock(), EVA)
    assert _at_the_page(mode, {}).code == "BYPASS_NOT_ALLOWED"
    forbid(mode.folder)
    assert _at_the_page(mode, {}).code == "BYPASS_NOT_ALLOWED"


@pytest.mark.spec("ARBORA-OPS-R918.29.1")
def test_no_second_approver_is_asked_unless_the_tenant_says_so(mode: Mode) -> None:
    from arbora.api.invoke.approval_rules import default_rules
    from arbora.api.ops.bypass import operations

    assert default_rules("tenant:one", operations()) == []
    assert _at_the_page(mode, {}).code == "OK"
    rule = {"gate_class": "publishing", "expires_in_ms": 60_000}
    mode.host.rules[f"{NAME}.on"] = {**rule, "approver_roles": ["editors"]}
    assert _at_the_page(mode, {}).code == "APPROVAL_REQUIRED"


@pytest.mark.spec("ARBORA-OPS-R918.29.2")
def test_off_holds_from_the_next_call(mode: Mode) -> None:
    switched_on(mode.host.bypass.switch, ED)
    mode.as_session(_session())
    assert mode.run()[1].code == "OK"
    # An agent run of the person can end it as well; it can not start it.
    _as(mode, used_by=SessionUse.RUN)
    with agent_run():
        assert _ask(mode, "off", idempotency_key="k2").code == "OK"
    mode.as_session(_session())
    assert mode.run()[1].code == "APPROVAL_REQUIRED"


@pytest.mark.spec("ARBORA-OPS-R918.29.2")
def test_nobody_ends_or_sees_the_mode_of_somebody_else(mode: Mode) -> None:
    switched_on(mode.host.bypass.switch, ED, f"{ED}/s1")
    seen = _state(mode, EVA)
    assert (seen["on"], seen["switches"], seen["allowed"]) == (False, [], True)
    assert seen["on_for_somebody"] is True
    assert _ask(mode, "off", idempotency_key="k3").code == "OK"
    assert _state(mode)["on"] is True
    # Somebody whom the host does not name learns only that it is on for somebody.
    allow(mode.folder, mode.host.leases.clock(), ED)
    switched_on(mode.host.bypass.switch, ED)
    seen = _state(mode, EVA)
    assert (seen["on"], seen["allowed"]) == (False, False)
    assert seen["on_for_somebody"] is True and ED not in str(seen)


@pytest.mark.spec("ARBORA-OPS-R918.29.2")
def test_a_person_reads_what_the_mode_covers_and_what_it_never_does(mode: Mode) -> None:
    state = _state(mode)
    assert state["page"] == "/console/bypass" and state["clients"] == ["editor"]
    assert "read passwords, send data and extend this mode" in state["warning"]
    assert any("Payments" in line for line in state["stays"])
    assert any("no foreign site is covered" in line for line in state["stays"])


@pytest.mark.spec("ARBORA-OPS-R918.29.1")
def test_own_sessions_are_found_by_their_runs_and_their_connections(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from arbora.a2a import own_sessions
    from arbora.a2a.own_sessions import OwnSessions

    rows = [{"a2a_owner_ref": "ed", "a2a_context_id": "c1"}]
    rows += [{"a2a_owner_ref": "ed", "a2a_folder_session": "f1"}]

    def listed(*, metadata_match: Any, cursor: Any, **_kw: Any) -> Any:
        found = [r for r in rows if metadata_match.items() <= r.items()]
        # A page can be empty although there is a next one.
        if cursor is None:
            return {"items": [], "next_cursor": "2"}
        return {"items": [{"metadata": r} for r in found], "next_cursor": None}

    works = SimpleNamespace(work_items=SimpleNamespace(list=listed))
    authority = SimpleNamespace(
        _owner_ref=lambda session: session.actor.actor_id,
        _owned=lambda item, owner: item["metadata"]["a2a_owner_ref"] == owner,
        work_engine=lambda: works,
    )
    own = OwnSessions(SimpleNamespace(authority=authority))
    monkeypatch.setattr(own_sessions, "use_session", nullcontext)
    own.held = {("ed", "open"): object()}

    def has(person: str, name: str) -> bool:
        return asyncio.run(own.has(_session(actor_id=person), name))

    assert all(has("ed", name) for name in ("c1", "f1", "open"))
    assert not any(has("eva", name) for name in ("c1", "f1", "open"))
    assert not has("ed", "c2")
