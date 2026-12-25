"""A connector is served as soon as the engine shows its pack (ARBORA-FLEET-R041.17.11)."""

from __future__ import annotations

import asyncio
import itertools
from collections.abc import Callable
from functools import partial
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.fleet import onboarding_service, serving_catalog
from arbora.fleet.onboarding_capture import FleetEndpoint
from arbora.fleet.onboarding_pass import OnboardingReport
from arbora.fleet.onboarding_service import FAULT_RETRY_S, FleetOnboardingService
from arbora.fleet.pack_showing import (
    INITIAL,
    SHOW_EDGES,
    TERMINALS,
    PackShowing,
    ShowEvent,
    ShowState,
    ShowTransitionRefused,
    transition,
)
from tests.fleet.test_fleet_onboarding import _Mux, _onboarding, _run_in_session, eg
from tests.fleet.test_pack_overview import _page, _row

__all__ = ["eg"]

pytestmark = pytest.mark.spec("ARBORA-FLEET-R041.17.11")

FLEET = [f"connector-{number:03}" for number in range(109)]
ENDPOINTS = tuple(FleetEndpoint(name, f"http://{name}/mcp") for name in FLEET)
FIRST = frozenset(FLEET[:49])
PENDING = {"projection": "pending"}
FAILED = {"projection": "failed", "code": "PACK_GRAPH_REFUSED", "detail": "why"}


class _Engine:
    """Projects one pack after the other: the first ones are through at the import."""

    def __init__(self, left: dict[str, Any] | None = None) -> None:
        self.asked = 0
        self.shown = set(FIRST)
        #: How the packs that never come through read, instead of being projected.
        self.left = left or {}

    def overview(self, _params: Any, _key: Any) -> Any:
        self.asked += 1
        self.shown |= set(FLEET[: 49 + 20 * self.asked]) - self.left.keys()
        return _page(*(_row(name, "0" * 64, **self._more(name)) for name in FLEET))

    def _more(self, name: str) -> dict[str, Any]:
        said = self.left.get(name, PENDING)
        return {} if name in self.shown else {"projection": said, "catalog": "waiting"}


class _Catalog(_Mux):
    """The multiplexer; a read of its catalog holds what the engine shows."""

    def __init__(self, engine: _Engine) -> None:
        super().__init__({})
        self.engine = engine
        self._fleet_catalog_reader = SimpleNamespace(forget=lambda: None)
        self.read_at: list[int] = []

    def _read(self) -> dict[str, Any]:
        super()._read()
        self.catalog |= dict.fromkeys(self.engine.shown, {})
        self.read_at.append(len(self.catalog))
        return self.catalog


Start = Callable[..., tuple[FleetOnboardingService, _Catalog]]


@pytest.fixture
def start(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> Start:
    """A start of arbora whose pass imports the fleet, ``new`` packs or known ones."""
    registry = request.getfixturevalue("eg")
    monkeypatch.setattr(serving_catalog, "LOOK_LEAST_S", 0.01)
    monkeypatch.setattr(serving_catalog, "CATALOG_RETRY_S", 0.01)

    async def imports(*_args: Any, progress: Any, **_named: Any) -> OnboardingReport:
        report = OnboardingReport(imported=set(FLEET), changed=set(pack_is_new))
        report.onboarded, report.through = list(FLEET), set(FLEET)
        progress(report)
        await asyncio.sleep(0)
        return report

    pack_is_new: list[str] = []
    monkeypatch.setattr(onboarding_service, "onboard_fleet", imports)
    monkeypatch.setattr(FleetOnboardingService, "endpoints", lambda _self: ENDPOINTS)

    def begin(engine: _Engine, *, new: bool = True) -> Any:
        pack_is_new[:] = FLEET if new else []
        onboarding = _onboarding(registry)
        monkeypatch.setattr(registry, "_on_overview", engine.overview, raising=False)
        mux = _Catalog(engine)
        return FleetOnboardingService(onboarding=onboarding, multiplexer=mux), mux

    return begin


@pytest.mark.parametrize("new", [True, False])
def test_what_the_first_read_lacks_is_served_once_it_is_projected(
    start: Start, new: bool
) -> None:
    """Also after a stop in between: the next start meets packs that are not shown yet."""
    engine = _Engine()
    service, mux = start(engine, new=new)
    _run_in_session(service.run_pass())
    assert mux.admitted_connectors() == set(FLEET)
    assert mux.read_at[0] < len(FLEET), "the first read came before the last projection"
    assert engine.asked <= 6


@pytest.mark.spec("ARBORA-FLEET-R041.32")
def test_a_pack_that_a_handshake_imported_is_shown_and_named_when_it_is_not(
    start: Start, monkeypatch: pytest.MonkeyPatch
) -> None:
    shown, stuck = FLEET[0], FLEET[-1]
    service, mux = start(_Engine({stuck: FAILED}))
    mux.catalog = dict.fromkeys(FLEET, {})  # each with the pack before this one
    monkeypatch.setattr(mux, "catalog_ready", True, raising=False)
    _run_in_session(service.show_replaced(shown))
    assert mux.read_at and not service.wake.is_set()

    _run_in_session(service.show_replaced(stuck))
    assert service.wake.is_set(), "the next pass comes at once"
    assert stuck not in service._finished()


def _short_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        serving_catalog, "PackShowing", partial(PackShowing, wait_s=0.2)
    )


def test_a_pack_that_never_shows_is_named_with_its_reason(
    start: Start, monkeypatch: pytest.MonkeyPatch
) -> None:
    refused, slow = FLEET[-1], FLEET[-2]
    service, mux = start(_Engine({refused: FAILED, slow: PENDING}))
    _short_wait(monkeypatch)
    _run_in_session(service.run_pass())
    assert mux.admitted_connectors() == set(FLEET[:-2])
    shown = (mux._fleet_onboarding or {})["surfaces"]
    said = {
        n: (shown[n]["onboarding_state"], shown[n]["projection"]["code"]) for n in shown
    }
    assert said == {
        refused: ("imported_projection_failed", "PACK_GRAPH_REFUSED"),
        slow: ("imported_not_shown", "PACK_NOT_SHOWN_IN_TIME"),
    }
    # The next pass looks for both, soon at first and then rarer.
    assert service._not_shown == {refused, slow}
    assert service._until_next_pass() == FAULT_RETRY_S
    assert service._until_next_pass() == 2 * FAULT_RETRY_S
    service._not_shown.clear()
    assert service._until_next_pass() == service.interval_s


def test_without_an_answer_of_the_engine_the_catalog_is_read_instead(
    start: Start, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = _Engine()
    answer = engine.overview

    def refused(params: Any, key: Any) -> Any:
        answer(params, key)
        raise ConnectionError("gone")

    monkeypatch.setattr(engine, "overview", refused)
    service, mux = start(engine)
    _run_in_session(service.run_pass())
    assert mux.admitted_connectors() == set(FLEET)


def test_a_catalog_that_can_not_be_read_ends_the_pass_and_names_everyone(
    start: Start,
) -> None:
    service, mux = start(_Engine())
    mux.error = RuntimeError("the catalog changes a running server")
    _run_in_session(service.run_pass())
    surfaces = (mux._fleet_onboarding or {})["surfaces"]
    assert surfaces.keys() == set(FLEET) == service._not_shown
    assert {s["onboarding_state"] for s in surfaces.values()} == {"imported_not_shown"}


def _pack(state: str, catalog: str = "written", code: str = "") -> Any:
    projection = SimpleNamespace(projection=state, code=code, detail="")
    return SimpleNamespace(head=object(), projection=projection, catalog=catalog)


@pytest.mark.parametrize(
    ("row", "after"),
    [
        (_pack("applied"), ShowState.READABLE),
        (_pack("none"), ShowState.READABLE),
        (_pack("applied", "waiting"), ShowState.PROJECTING),
        (_pack("pending"), ShowState.PROJECTING),
        (_pack("failed", code="ANY"), ShowState.FAILED),
        # Only the schema is too large: the tools are served all the same.
        (_pack("failed", code="SCHEMA_SOURCES_TOO_LARGE"), ShowState.READABLE),
        (
            SimpleNamespace(head=None, projection=SimpleNamespace()),
            ShowState.PROJECTING,
        ),
        (None, ShowState.PROJECTING),
    ],
)
def test_what_the_engine_says_about_a_pack(row: Any, after: ShowState) -> None:
    shows = PackShowing()
    shows.imported(["a"], changed=["a"])
    shows.look({"a": row})
    assert shows.state("a") is after


def test_the_wait_ends_also_for_a_pack_that_no_read_holds() -> None:
    now = [0.0]
    shows = PackShowing(wait_s=10, clock=lambda: now[0])
    shows.imported(["a", "b"], changed=[])
    shows.read(["a", "b"], held=["b"])
    assert shows.look({"a": _pack("applied")}) == set()
    shows.read(["a"], held=[])
    now[0] = 10.0
    assert shows.waited_s() == 10.0
    assert shows.look({"a": _pack("applied")}) == {"a"}
    assert (shows.state("a"), shows.state("b")) == (ShowState.LATE, ShowState.SERVED)
    shows.imported(["a"], changed=["a"])  # a report names it again
    assert shows.state("a") is ShowState.LATE


@pytest.mark.parametrize(
    ("waited", "pause"), [(0, 0.5), (15, 0.75), (59, 1.0), (60, 3.0), (200, 5.0)]
)
def test_the_engine_is_asked_often_during_a_start_and_rarely_later(
    waited: float, pause: float
) -> None:
    now = [0.0]
    shows = PackShowing(clock=lambda: now[0])
    shows.imported(["a"], changed=["a"])
    now[0] = waited
    serving = serving_catalog.ServingCatalog(None, ["a"], lambda: True, shows=shows)
    assert serving._pause() == pause


@pytest.mark.parametrize("event", ShowEvent)
@pytest.mark.parametrize("state", ShowState)
def test_every_edge_of_the_machine_and_every_refusal(
    state: ShowState, event: ShowEvent
) -> None:
    after = SHOW_EDGES.get((state, event))
    if after is not None:
        assert transition(state, event) is after
        return
    with pytest.raises(ShowTransitionRefused) as refusal:
        transition(state, event)
    assert (refusal.value.from_state, refusal.value.event) == (state, event)
    assert refusal.value.code == "SHOW_TRANSITION_ILLEGAL"


def test_the_machine_has_no_state_without_a_way_in_or_out() -> None:
    assert {*INITIAL, *SHOW_EDGES.values()} == set(ShowState)
    # Only another pack opens a connector again that the pass has done with.
    again = set(itertools.product(ShowState, [ShowEvent.REPLACED]))
    assert again <= SHOW_EDGES.keys()
    goes_on = dict(SHOW_EDGES.keys() - again).keys()
    assert goes_on == set(ShowState) - set(TERMINALS)
