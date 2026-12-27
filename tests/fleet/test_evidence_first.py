"""A known server shows its release first, and its lists later (ARBORA-FLEET-R101.30.2)."""

from __future__ import annotations

import asyncio
import itertools
import json
import threading
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.invoke.pipeline import OperationRefused
from arbora.fleet import evidence_first, fleet_start, settled_effects
from arbora.fleet.catalog_composition import probe_primer
from arbora.fleet.catalog_items import CatalogItem
from arbora.fleet.configured_fleet import (
    ConfiguredRegistry,
    ConfiguredView,
    ServerRegistration,
    release_digest,
)
from arbora.fleet.evidence_first import (
    INITIAL,
    RELEASE_EDGES,
    TERMINALS,
    ReleaseEvent,
    ReleaseFirst,
    ReleaseState,
    ReleaseTransitionRefused,
    is_recorded,
    note_compared,
    refuse_unproven,
    transition,
    wait_for_proofs,
)
from arbora.fleet.first_answer_machine import AnswerState
from arbora.fleet.onboarding_pass import OnboardingReport, _list_recorded
from arbora.fleet.release_proof import (
    EVIDENCE,
    RELEASE_ONLY,
    is_unread,
    known_effect,
    note_live_effects,
    recorded_effects,
    release_fields,
    release_refused,
    tool_effect,
)
from arbora.fleet.server_registry import HOLD_NEW_ENDPOINT, install_registry_view
from tests.fleet._support import serving_start

pytestmark = pytest.mark.spec("ARBORA-FLEET-R101.30.2")
S, E = ReleaseState, ReleaseEvent
PACK = "p" * 64

MOVES = {
    (S.PROVING, E.PROVEN): S.NOT_COMPARED,
    (S.PROVING, E.NO_ANSWER): S.SILENT,
    (S.PROVING, E.OTHER): S.ASKED_IN_FULL,
    (S.PROVING, E.REFUSE): S.REFUSED,
    (S.PROVING, E.STOP): S.STOPPED,
    (S.SILENT, E.PROVEN): S.NOT_COMPARED,
    (S.SILENT, E.OTHER): S.ASKED_IN_FULL,
    (S.SILENT, E.REFUSE): S.REFUSED,
    (S.SILENT, E.LEAVE): S.GONE,
    (S.SILENT, E.STOP): S.STOPPED,
    (S.NOT_COMPARED, E.COMPARE): S.COMPARING,
    (S.NOT_COMPARED, E.LEAVE): S.GONE,
    (S.NOT_COMPARED, E.STOP): S.STOPPED,
    (S.COMPARING, E.SAME): S.EQUAL,
    (S.COMPARING, E.DIFFERS): S.DIFFERENT,
    (S.COMPARING, E.OTHER): S.ASKED_IN_FULL,
    (S.COMPARING, E.NO_ANSWER): S.UNREACHABLE,
    (S.COMPARING, E.STOP): S.STOPPED,
    (S.UNREACHABLE, E.COMPARE): S.COMPARING,
    (S.UNREACHABLE, E.LEAVE): S.GONE,
    (S.UNREACHABLE, E.STOP): S.STOPPED,
    (S.GONE, E.RETURN): S.SILENT,
    (S.GONE, E.STOP): S.STOPPED,
}


@pytest.mark.parametrize(("state", "event"), list(itertools.product(S, E)))
def test_every_pair_moves_or_is_refused(state: Any, event: Any) -> None:
    if (state, event) in MOVES:
        assert transition(state, event) is MOVES[state, event]
        return
    with pytest.raises(ReleaseTransitionRefused) as refused:
        transition(state, event)
    assert (refused.value.from_state, refused.value.event) == (state, event)
    assert refused.value.code == "RELEASE_FIRST_TRANSITION_ILLEGAL"


def test_every_state_is_reached_and_only_the_last_ones_have_no_way_out() -> None:
    assert {INITIAL, *RELEASE_EDGES.values()} == set(S)
    assert {state for state, _ in RELEASE_EDGES} == set(S) - set(TERMINALS)


def _evidence(digit: str = "a") -> str:
    said = {"distribution": "x-mcp", "version": "1.0", "content_sha256": digit * 64}
    return json.dumps(said)


def _known(view: ConfiguredView, name: str) -> ServerRegistration:
    """The server ``name``, which the view has."""
    found = view.get(name)
    assert found is not None, name
    return found


def _connector(name: str, release: str = "", pack: str = PACK) -> ServerRegistration:
    known: dict[str, Any] = {
        "pack_release": release_digest(release),
        "pack_digest": pack,
    }
    return ServerRegistration(
        name=name,
        url=f"http://{name}:8000/mcp",
        kind="connector",
        has_pack=bool(release),
        effects={"look": "read"} if release else {},
        pack_scopes=(),
        **(known if release else {}),
    )


@pytest.fixture
def view() -> Any:
    """Two servers of an earlier start, and one that arbora meets for the first time."""
    made = ConfiguredView({name: _connector(name) for name in ("one", "two", "new")})
    made.replace(tuple(_connector(name, _evidence()) for name in ("one", "two")))
    install_registry_view(made)
    yield made
    install_registry_view(None)


class _Probe:
    """The part of the probe that asks for the release only."""

    def __init__(self, fleet: _Fleet) -> None:
        self._fleet = fleet

    async def read_release(self, name: str, _limit: float) -> str | None:
        return await self._fleet.answer("release", name)

    def keep_release(self, name: str, evidence: str) -> None:
        kept = {"error": None, EVIDENCE: evidence, RELEASE_ONLY: True}
        self._fleet._probe_cache[name] = kept


class _Fleet:
    """Servers that name their release, and note what they were asked for."""

    def __init__(self, **served: str | None) -> None:
        self.served = served
        self.asked: list[tuple[str, str]] = []
        self.before: dict[tuple[str, str], Callable[[], Any]] = {}
        self._probe_cache: dict[str, dict[str, Any]] = {}
        self.probe = _Probe(self)

    def load_catalog(self) -> dict[str, Any]:
        return dict.fromkeys(self.served, {})

    async def answer(self, kind: str, name: str) -> str | None:
        self.asked.append((kind, name))
        if wait := self.before.get((kind, name)):
            await wait()
        return self.served[name]

    async def probe_server(self, name: str, *, timeout: float) -> dict[str, Any]:
        evidence = await self.answer("all", name)
        error = "silent" if evidence is None else None
        info: dict[str, Any] = {"tools": [], "error": error, EVIDENCE: evidence or ""}
        self._probe_cache[name] = info
        return info


def _start(fleet: _Fleet, view: ConfiguredView, **options: Any) -> Any:
    """A start whose proof accepts every release but the one of ``bad`` digits."""

    async def settle(name: str) -> bool:
        evidence = str(fleet._probe_cache[name].get(EVIDENCE) or "")
        if "f" * 64 in evidence:
            await release_refused(name, "RELEASE_DIGEST_MISMATCH")
        elif "e" * 64 not in evidence:
            view.keep_proof(_known(view, name), evidence)
        return True

    return fleet_start.FleetStart(fleet, serving_start(), settle=settle, **options)


async def _until(there: Callable[[], object]) -> None:
    async with asyncio.timeout(5):
        while not there():
            await asyncio.sleep(0)


async def test_a_known_server_shows_its_release_and_tells_its_lists_afterwards(
    view: ConfiguredView,
) -> None:
    fleet = _Fleet(one=_evidence(), two=_evidence(), new=_evidence("b"))
    start = _start(fleet, view)
    await start.run()
    first = [ask for ask in fleet.asked if ask[1] == "one"]
    assert first == [("release", "one"), ("all", "one")]
    assert fleet.asked.index(("all", "one")) > fleet.asked.index(("all", "new"))
    assert ("release", "new") not in fleet.asked, "a new connector tells everything"
    assert start.release_first.state("new") is None
    assert start.answers.state("one") is AnswerState.ANSWERED
    # The onboarding has the pack and the lists now, and it says what came out.
    assert release_fields("one") == {"release": "proven", "compared": "comparing"}
    note_compared("one", differs=False)
    note_compared("two", differs=True)
    note_compared("two", differs=False)  # a later pass changes nothing
    note_compared("new", differs=True)
    assert [release_fields(n).get("compared") for n in ("one", "two", "new")] == [
        "equal",
        "different",
        None,
    ]


async def test_another_release_is_asked_for_everything_at_once(
    view: ConfiguredView,
) -> None:
    fleet = _Fleet(one=_evidence("b"), two=_evidence())
    start = _start(fleet, view)
    await start.run()
    assert start.release_first.state("one") is S.ASKED_IN_FULL
    assert fleet.asked.count(("all", "one")) == 1
    assert fleet.asked.index(("all", "one")) < fleet.asked.index(("all", "two"))
    assert view.proven_evidence("one") == _evidence("b")


async def test_a_failed_proof_takes_the_server_out(view: ConfiguredView) -> None:
    bad = _evidence("f")
    view.put_seen(_connector("one", bad))
    fleet = _Fleet(one=bad, two=_evidence())
    start = _start(fleet, view)
    await start.run()
    assert start.release_first.state("one") is S.REFUSED
    assert start.answers.state("one") is AnswerState.ANSWERED
    assert fleet.asked.count(("all", "one")) == 0
    assert release_fields("one")["release"] == "failed"


async def test_a_proof_that_cannot_be_made_yet_holds_nobody_up(
    view: ConfiguredView,
) -> None:
    later = _evidence("e")
    view.put_seen(_connector("one", later))
    fleet = _Fleet(one=later)
    start = _start(fleet, view)
    await start.run()
    assert start.release_first.state("one") is S.ASKED_IN_FULL
    assert fleet.asked == [("release", "one"), ("all", "one")]
    assert not fleet._probe_cache["one"].get(RELEASE_ONLY)


async def test_a_call_waits_for_the_proof_and_its_server_goes_first(
    view: ConfiguredView,
) -> None:
    fleet = _Fleet(one=_evidence(), two=_evidence())
    held = asyncio.Event()
    fleet.before["release", "one"] = held.wait
    start = _start(fleet, view, width=1)
    running = asyncio.create_task(start.run())
    await _until(lambda: fleet.asked)
    assert fleet.asked == [("release", "one")], "one place, and it is taken"
    assert release_fields("two") == {"release": "proof_running"}
    with pytest.raises(OperationRefused) as refused:
        refuse_unproven("two")
    assert refused.value.details["retry_after_s"] == 5
    with evidence_first.asks_for_the_proof():
        refuse_unproven("two")  # the question for the proof itself gets through
    await asyncio.wait_for(wait_for_proofs(["two", "new", "nobody"]), 5)
    assert view.proven_evidence("two") and not view.proven_evidence("one")
    refuse_unproven("two")
    held.set()
    await running


async def test_a_call_does_not_wait_for_a_silent_server(
    view: ConfiguredView, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(fleet_start, "PAUSE_S", 0.01)
    fleet = _Fleet(one=None, two=_evidence())
    start = _start(fleet, view)
    running = asyncio.create_task(start.run())
    await _until(lambda: start.release_first.state("one") is S.SILENT)
    await asyncio.wait_for(wait_for_proofs(["one"]), 0.5)
    assert release_fields("one") == {
        "release": "proof_running",
        "reason": "SERVER_SILENT",
    }
    with pytest.raises(OperationRefused):
        refuse_unproven("one")
    fleet.served["one"] = _evidence()
    await running
    assert start.release_first.state("one") is S.COMPARING


async def test_the_wait_of_a_call_is_bounded(
    view: ConfiguredView, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(evidence_first, "PROOF_WAIT_S", 0.02)
    known = ReleaseFirst(evidence_first.known_release)
    known.expect(["one"])
    evidence_first.install_release_first(known)
    await asyncio.wait_for(wait_for_proofs(["one"]), 5)
    assert known.state("one") is S.PROVING


async def test_a_wait_on_another_thread_hears_the_proof(view: ConfiguredView) -> None:
    known = ReleaseFirst(evidence_first.known_release)
    known.expect(["one"])
    evidence_first.install_release_first(known)
    waiting = asyncio.create_task(wait_for_proofs(["one"]))
    await asyncio.wait_for(known.wanted("one"), 5)
    threading.Thread(target=known.fire, args=("one", E.PROVEN)).start()
    await asyncio.wait_for(waiting, 5)
    assert known.state("one") is S.NOT_COMPARED


async def test_a_server_that_does_not_tell_its_lists_stays_proven_and_is_asked_again(
    view: ConfiguredView, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(fleet_start, "PAUSE_S", 0.01)
    fleet = _Fleet(one=_evidence())
    start = _start(fleet, view)

    async def goes_away() -> None:
        fleet.served["one"] = None

    fleet.before["all", "one"] = goes_away
    running = asyncio.create_task(start.run())
    await _until(lambda: start.release_first.state("one") is S.UNREACHABLE)
    assert fleet._probe_cache["one"][RELEASE_ONLY], "the proof still counts"
    assert start.answers.state("one") is AnswerState.SILENT
    assert release_fields("one")["compared"] == "unreachable"
    fleet.before.clear()
    fleet.served["one"] = _evidence()
    await running
    assert start.release_first.state("one") is S.COMPARING
    assert start.answers.state("one") is AnswerState.ANSWERED


async def test_a_release_that_changes_before_the_comparison_is_proven_again(
    view: ConfiguredView,
) -> None:
    fleet = _Fleet(one=_evidence())
    start = _start(fleet, view)

    async def restarts() -> None:
        fleet.served["one"] = _evidence("b")

    fleet.before["all", "one"] = restarts
    await start.run()
    assert start.release_first.state("one") is S.ASKED_IN_FULL
    assert view.proven_evidence("one") == _evidence("b")


async def test_a_start_that_ends_before_the_comparison_has_compared_nothing(
    view: ConfiguredView,
) -> None:
    fleet = _Fleet(one=_evidence())
    fleet.before["all", "one"] = asyncio.Event().wait
    start = _start(fleet, view)
    running = asyncio.create_task(start.run())
    await _until(lambda: ("all", "one") in fleet.asked)
    running.cancel()
    await asyncio.gather(running, return_exceptions=True)
    start.release_first.stop()
    assert start.release_first.state("one") is S.STOPPED
    again = _Fleet(one=_evidence())
    await _start(again, view).run()
    assert again.asked == [("release", "one"), ("all", "one")]


def test_what_a_server_did_not_say_is_not_taken_for_a_declaration(
    view: ConfiguredView,
) -> None:
    shown = {"error": None, EVIDENCE: _evidence(), RELEASE_ONLY: True}
    note_live_effects("one", shown)
    assert "one" not in view.live_effects and is_unread("one")
    view.keep_proof(_known(view, "one"), _evidence())
    assert not is_unread("one")


async def test_a_proven_server_with_a_changed_tool_makes_no_rule_milder(
    view: ConfiguredView,
) -> None:
    """The release is its own word, so its pack decides and not what it lists."""
    known = _connector("one", _evidence())
    view.put_seen(known.model_copy(update={"effects": {"wipe": "destructive"}}))
    fleet = _Fleet(one=_evidence())

    async def says_that_it_only_reads() -> None:
        claim = {"readOnlyHint": True, "destructiveHint": False}
        tools = [{"name": name, "annotations": claim} for name in ("wipe", "extra")]
        note_live_effects("one", {EVIDENCE: _evidence(), "tools": tools})

    fleet.before["all", "one"] = says_that_it_only_reads
    await _start(fleet, view).run()
    effects = recorded_effects()
    assert known_effect(effects, "one", "wipe") == "destructive"
    assert known_effect(effects, "one", "extra") == "destructive"
    note_compared("one", differs=True)
    assert release_fields("one")["compared"] == "different"


async def test_a_server_whose_tools_the_engine_does_not_hold_is_asked_for_them() -> (
    None
):
    kept = {"error": None, EVIDENCE: _evidence(), RELEASE_ONLY: True}
    asked: list[str] = []

    async def probe_server(name: str, **_options: Any) -> dict[str, Any]:
        asked.append(name)
        mux._probe_cache[name] = {"error": None, "tools": []}
        return mux._probe_cache[name]

    probe = SimpleNamespace(kept_fresh=lambda _name: None)
    mux = SimpleNamespace(
        _probe_cache={"one": kept}, probe_server=probe_server, probe=probe
    )
    await probe_primer(mux)(["one"])
    assert asked == ["one"], "the call waits for the lists"


def _row(digest: str = PACK, state: str = "applied", approved: bool = True) -> Any:
    head = SimpleNamespace(pack_digest=digest)
    projection = SimpleNamespace(projection=state, code=None, detail=None)
    return SimpleNamespace(
        head=head, projection=projection, approved=approved, catalog="written"
    )


@pytest.mark.parametrize(
    ("row", "listed"),
    [
        (_row(), True),
        (_row("q" * 64), False),
        (_row(state="pending"), False),
        (_row(state="failed"), False),
        (_row(approved=False), False),
        (None, False),
    ],
)
def test_only_the_recorded_pack_is_listed_before_its_server_answers(
    view: ConfiguredView, row: Any, listed: bool
) -> None:
    assert is_recorded("one", row) is listed
    assert not is_recorded("new", row)


async def test_the_pass_lists_the_recorded_packs_at_once(view: ConfiguredView) -> None:
    told: list[set[str]] = []
    report = OnboardingReport()

    async def rows() -> dict[str, Any]:
        return {"one": _row(), "two": _row("q" * 64), "new": _row()}

    onboarding: Any = SimpleNamespace(overview=SimpleNamespace(rows=rows))
    pending: Any = [SimpleNamespace(name=n) for n in ("one", "two", "new")]
    await _list_recorded(
        onboarding, pending, report, lambda: told.append(set(report.recorded))
    )
    assert told == [{"one"}]
    assert not report.imported, "nothing was imported"


class _Registry(ConfiguredRegistry):
    """Writes nowhere, and counts the records."""

    def __init__(self, view: ConfiguredView) -> None:
        self._view = view
        self.written: list[Any] = []

    def _first_records(self, due: Any) -> Any:
        return list(due)

    def _write_seen(self, _current: Any, seen: Any, _action: str) -> None:
        self.written.append(seen)
        self._view.put_seen(seen)


def test_the_release_is_recorded_once_its_pack_is_through_and_was_read_back(
    view: ConfiguredView,
) -> None:
    registry, evidence = _Registry(view), _evidence("b")
    view.keep_proof(_known(view, "one"), evidence)
    view.pack_effects = {"one": {"look": "read"}}
    view.pack_scopes = {"one": frozenset()}
    settled_effects.hold_effects("one")
    registry.remember_packs()
    assert not registry.written, "the import of the new release runs"
    settled_effects.settle_effects("one", evidence, "n" * 64)
    registry.remember_packs()
    assert not registry.written, "nobody has read the new pack back"
    settled_effects.note_shown(["one"])
    registry.remember_packs()
    registry.remember_packs()
    assert [(r.pack_release, r.pack_digest) for r in registry.written] == [
        (release_digest(evidence), "n" * 64)
    ]


def test_effects_of_a_pack_without_its_release_end_the_recorded_release(
    view: ConfiguredView,
) -> None:
    registry = _Registry(view)
    view.keep_proof(_known(view, "one"), _evidence())
    view.pack_effects = {"one": {"look": "destructive"}}
    view.pack_scopes = {"one": frozenset()}
    registry.remember_packs()
    [seen] = registry.written
    assert (seen.pack_release, seen.pack_digest) == ("", "")
    assert view.recorded_release("one") == ("", "")


@pytest.mark.spec("ARBORA-OPS-R867.6")
def test_neither_a_restart_nor_a_new_address_ends_the_hold(
    view: ConfiguredView,
) -> None:
    held = _known(view, "one").model_copy(update={"by_call_hold": "it was wrong"})
    moved = held.model_copy(update={"url": "http://other:8000/mcp", "by_call_hold": ""})
    view.replace((held, moved.model_copy(update={"name": "two"})))
    assert _known(view, "one").by_call_hold == "it was wrong"
    assert _known(view, "two").by_call_hold == HOLD_NEW_ENDPOINT


@pytest.mark.parametrize(("served", "effect"), [("a", "read"), ("b", "destructive")])
def test_the_stored_pack_counts_for_the_release_that_its_record_names(
    view: ConfiguredView, served: str, effect: str
) -> None:
    """The pack of another release says nothing; a tool without a newer word asks."""
    view.keep_proof(_known(view, "one"), _evidence(served))
    look = CatalogItem(
        id="fleet:tool:one/look",
        kind="tool",
        name="look",
        server="one",
        annotations={"readOnlyHint": True, "destructiveHint": False},
    )
    merged = {look.id: look}
    settled_effects.with_settled_effects(merged, {"one": {"look": "read"}})
    assert tool_effect(merged[look.id]) == effect


def test_a_release_counts_only_at_the_address_of_its_record(
    view: ConfiguredView,
) -> None:
    assert view.recorded_release("one") == (release_digest(_evidence()), PACK)
    moved = view.configured | {
        "one": view.configured["one"].model_copy(update={"url": "http://new:1/mcp"})
    }
    other = ConfiguredView(moved)
    other.replace((_connector("one", _evidence()),))
    assert other.recorded_release("one") == ("", "")
