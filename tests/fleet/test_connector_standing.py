"""What one process takes from a connector counts in every other (ARBORA-FLEET-R101.42).

Two views over one engine stand for two processes. The second one learns what the first
has recorded from the answer that each call gets from the engine, and from nothing else.
"""

from __future__ import annotations

import asyncio
from contextvars import ContextVar
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.fleet.admission import admission
from arbora.fleet.configured_fleet import ConfiguredRegistry, learn_registration
from arbora.fleet.release_proof import (
    confirmed_effects,
    keep_proof,
    prove,
    release_refused,
    taken_out,
)
from arbora.fleet.server_admin import ServerAdmin
from arbora.fleet.server_registry import install_registry_view, registration_node
from arbora.security.actor_context import SessionUse
from tests.fleet.external_support import FakeEngine
from tests.fleet.test_fleet_onboarding import _session
from tests.fleet.test_release_proof import ONE, _evidence, _registry, _view

pytestmark = pytest.mark.spec("ARBORA-FLEET-R101.42")
MISMATCH = "RELEASE_DIGEST_MISMATCH"


def _why(record: str) -> str:
    """Why the engine's record of the connector allows no use of it."""
    return admission(learn_registration("one", record)).why


class Process:
    """One arbora with its own memory, over the engine that all of them share."""

    def __init__(self, engine: FakeEngine, tmp_path: Any) -> None:
        self.engine = engine
        self.view = _view(tmp_path, one=ONE)
        self.registry: ConfiguredRegistry = _registry(engine, self.view)
        self.registry.load()
        self.followed: list[str] = []
        self.view.follow = self.followed.append
        self.view.record_proof = self._record

    async def _record(self, name: str) -> None:
        self.registry.remember_proof(name)

    def call(self) -> str:
        """Why a call that starts here now is refused; empty when it is not."""
        install_registry_view(self.view)
        node = self.engine.nodes.get(registration_node("one"))
        return _why(node["body_json"]) if node else ""

    def switch(self, desired: Any) -> None:
        self.registry.set_desired("one", desired, actor="person:admin")

    async def fail(self) -> None:
        install_registry_view(self.view)
        await release_refused("one", MISMATCH)


@pytest.fixture
def pair(tmp_path: Any) -> Any:
    engine = FakeEngine()
    yield Process(engine, tmp_path), Process(engine, tmp_path)
    install_registry_view(None)


@pytest.mark.parametrize(
    ("off", "why"),
    [
        ("disabled", "an administrator has switched the connector off"),
        ("removed", "an administrator has removed the connector"),
    ],
)
def test_a_switch_set_in_one_process_counts_in_the_other(
    pair: Any, off: str, why: str
) -> None:
    here, there = pair
    assert there.call() == ""
    here.switch(off)
    assert there.call() == why
    assert there.followed == ["one"]
    here.switch("enabled")
    assert there.call() == "" and there.followed == ["one", "one"]


async def test_a_failed_proof_counts_in_the_other_until_a_person_ends_it(
    pair: Any,
) -> None:
    here, there = pair
    await here.fail()
    assert MISMATCH in there.call() and MISMATCH in taken_out("one")
    assert MISMATCH in here.call()
    # The record names the failure; it does not say that a person switched it off.
    assert there.view.get("one").desired == "enabled"

    there.switch("enabled")
    assert there.call() == "" == here.call()
    assert here.view.get("one").desired == "enabled" and here.followed == ["one"]


async def test_a_new_check_that_succeeds_ends_the_failure(pair: Any) -> None:
    here, there = pair
    await here.fail()
    assert there.call()

    class Gate:
        async def prove(self, _session: Any, _server: str) -> dict[str, Any]:
            return {"state": "proven"}

    gate: Any = Gate()
    await prove(gate, "one", _evidence())
    assert there.call() == "" == here.call()


async def test_an_older_proof_does_not_end_a_failure(pair: Any) -> None:
    here, there = pair
    install_registry_view(there.view)
    keep_proof("one", _evidence())
    await here.fail()
    there.registry.remember_proofs()
    assert MISMATCH in there.call()


async def test_a_failure_that_was_not_written_is_written_later(
    pair: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    here, there = pair
    with monkeypatch.context() as broken:
        broken.setattr(here.registry, "_swap", lambda *_args: 1 / 0)
        await here.fail()
    assert here.view.proof_unwritten == {"one"} and there.call() == ""
    here.registry.remember_proofs()
    assert MISMATCH in there.call() and not here.view.proof_unwritten


def test_a_confirmation_counts_in_the_other(pair: Any) -> None:
    here, there = pair
    here.registry.confirm_connector(
        "one", approved={}, effects={"list": "read"}, actor="person:admin"
    )
    mark = there.view.proof_mark
    assert there.call() == ""
    assert confirmed_effects("one") == {"list": "read"}
    assert there.view.proof_mark is not mark


def test_an_older_record_changes_nothing_and_an_unreadable_one_refuses(
    pair: Any,
) -> None:
    here, _there = pair
    here.switch("enabled")
    old = here.engine.nodes[registration_node("one")]["body_json"]
    here.switch("disabled")
    assert here.view.learn(here.view.get("one").model_copy(update={"revision": 1})) is (
        False
    )
    assert here.view.get("one").desired == "disabled"
    assert _why(old) == ""  # what the engine says now counts
    assert "can not be read" in _why("{")


async def test_a_record_that_changes_meanwhile_is_read_again_at_once(
    pair: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    here, there = pair
    first = here.registry._swap

    def beaten(*args: Any) -> None:
        monkeypatch.setattr(here.registry, "_swap", first)
        there.switch("enabled")  # another process writes the record in between
        first(*args)

    monkeypatch.setattr(here.registry, "_swap", beaten)
    await here.fail()
    assert here.view.proof_unwritten == frozenset()
    assert MISMATCH in there.call()


async def test_a_failure_that_can_not_be_written_is_tried_again_soon(
    pair: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    here, there = pair
    admin = ServerAdmin(here.registry, SimpleNamespace(), _session())
    here.view.record_proof = admin.record_proof
    monkeypatch.setattr("arbora.fleet.server_admin.PROOF_RETRY_S", 0.02)
    kept, tries = here.registry._swap, []

    def away(*args: Any) -> None:
        tries.append(args)
        if len(tries) < 3:
            raise OSError("the engine is away")
        kept(*args)

    monkeypatch.setattr(here.registry, "_swap", away)
    await here.fail()
    assert here.view.proof_unwritten == {"one"}
    for _ in range(200):
        if not here.view.proof_unwritten:
            break
        await asyncio.sleep(0.02)
    assert len(tries) == 3 and MISMATCH in there.call()
    assert admin._late is None or not admin._late.is_alive()


async def test_a_switch_is_followed_as_the_process_and_not_as_the_person(
    pair: Any,
) -> None:
    from arbora.security.actor_context import ActorContext, current_actor, use_actor

    here, _there = pair
    seen: list[str] = []
    asked: ContextVar[str] = ContextVar("asked", default="nothing of the request")

    async def follows(_name: str, _config: Any) -> None:
        seen.extend((current_actor().actor_id, asked.get()))

    process, mux = _session(), SimpleNamespace(apply_registration=follows)
    admin = ServerAdmin(here.registry, mux, process)
    here.switch("disabled")
    with use_actor(ActorContext(actor_id="usr:ada", used_by=SessionUse.REQUEST)):
        asked.set("the request of ada")
        admin.follow("one")
    await asyncio.gather(*admin._following)
    assert seen == [process.actor.actor_id, "nothing of the request"]


@pytest.mark.spec("ARBORA-FLEET-R041.2.1")
async def test_a_connector_is_read_soon_after_each_change_a_person_makes(
    pair: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Registered, changed and switched on; not when it is switched off or no connector."""
    here, _there = pair
    install_registry_view(here.view)
    read: list[str] = []
    here.view.read_soon = read.append

    async def follows(_name: str, _config: Any) -> None: ...

    async def answers(_name: str, **_more: Any) -> dict[str, Any]:
        return {"error": "away"}

    mux = SimpleNamespace(
        apply_registration=follows, children={}, probe_server=answers, _probe_cache={}
    )
    admin = ServerAdmin(here.registry, mux, _session())
    caller = SimpleNamespace(principal="usr:admin")
    new = {"name": "two", "kind": "connector", "url": "https://two.example/mcp"}
    await admin.register(caller, new)
    assert read == ["two"]
    await admin.update(caller, {"name": "two", "url": "https://two.example/v2/mcp"})
    assert read == ["two"] * 2
    await admin.set_desired(caller, {"name": "two"}, "disabled")
    assert read == ["two"] * 2
    await admin.set_desired(caller, {"name": "two"}, "enabled")
    assert read == ["two"] * 3
    await admin.register(caller, {"name": "three", "url": "https://three.example/mcp"})
    assert read == ["two"] * 3


@pytest.mark.spec("ARBORA-FLEET-R091")
async def test_a_failed_server_is_tried_again_in_every_process(pair: Any) -> None:
    """Who may switch it on presses it once; the others read the newer record."""
    from arbora.security.actor_context import current_actor

    applied: list[str] = []
    tried: list[str] = []

    class Failed:
        def __init__(self, where: str) -> None:
            self.where, self.failed = where, True

        def retry(self) -> bool:
            tried.append(f"{self.where} as {current_actor().actor_id}")
            was, self.failed = self.failed, False
            return was

    async def follows(name: str, _config: Any) -> None:
        applied.append(name)

    session = _session()
    admins = []
    for where, process in zip(("here", "there"), pair, strict=True):
        children = {"one": Failed(where)}
        mux = SimpleNamespace(children=children, apply_registration=follows)
        admins.append(ServerAdmin(process.registry, mux, session))
        process.view.try_again = admins[-1].try_again
    here, there = pair
    install_registry_view(here.view)
    person = SimpleNamespace(principal="person:admin")
    await admins[0].set_desired(person, {"name": "one"}, "enabled")
    assert there.call() == "" == there.call()  # the second call reads the same record
    await asyncio.gather(*admins[1]._following)
    actor = session.actor.actor_id
    assert tried == [f"here as {actor}", f"there as {actor}"] and applied == []

    await admins[0].set_desired(person, {"name": "one"}, "enabled")
    assert applied == ["one"]  # it runs; enabling connects it anew, as before
