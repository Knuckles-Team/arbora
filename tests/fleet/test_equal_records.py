"""A server record that did not change makes no new catalogue (ARBORA-HOST-R053.5)."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.fleet.catalog_sources import CombinedFleetSource
from arbora.fleet.configured_fleet import (
    ConfiguredRegistry,
    ConfiguredView,
    configured_registrations,
)
from arbora.fleet.operator_file import Writer
from arbora.fleet.server_registry import (
    ServerRegistration,
    install_registry_view,
    registration_node,
)
from tests.fleet.conftest import stdio_fleet_authority  # noqa: F401
from tests.fleet.external_support import FakeEngine
from tests.fleet.test_approval_voucher import Host, _child, _code
from tests.fleet.test_configured_fleet import (
    INSIDE,
    _clean_view,  # noqa: F401
    _info,
    _registry,
    _view,
)

pytestmark = pytest.mark.spec("ARBORA-HOST-R053.5")

_URL = "https://8.8.4.4/mcp"


def _records(tmp_path: Path, *more: str) -> tuple[Any, ConfiguredView, Any]:
    """Two servers of the fleet file, both recorded, and what else the engine holds."""
    engine, view = FakeEngine(), _view(tmp_path, one=INSIDE, two=INSIDE)
    registry = _registry(engine, view)
    for name in ("one", "two"):
        registry.set_desired(name, "enabled", actor="op")
    for name in more:
        late = ServerRegistration(name=name, url=_URL)
        registry.register(late, actor="op")
    registry.load()
    return engine, view, registry


async def test_a_check_of_an_equal_record_makes_no_new_catalogue(
    tmp_path: Path,
) -> None:
    engine, view, registry = _records(tmp_path, "late")
    probes = {"one": _info("Read."), "two": _info("Read.")}
    merges: list[Any] = []
    snapshot = SimpleNamespace(servers=())

    class Source(CombinedFleetSource):
        def _merge(self, *given: Any) -> Any:
            merges.append(given)
            return super()._merge(*given)

    async def verified() -> Any:
        return snapshot

    async def live() -> Any:
        return probes

    async def sdk() -> Any:
        return []

    source = Source(verified=verified, live=live, sdk=sdk)
    before, first = {r.name: r for r in view.snapshot()}, await source()
    for name in ("one", "two", "late", "never-named"):
        assert registry.get(name) is before.get(name)
    registry.load()
    assert all(before[r.name] is r for r in view.snapshot())
    assert await source() is first and len(merges) == 1

    _other_process(engine, tmp_path).set_desired("one", "disabled", actor="op")
    assert registry.get("one") is not before["one"]
    await source()
    assert len(merges) == 2 and registry.get("two") is before["two"]


def _other_process(engine: Any, tmp_path: Path) -> ConfiguredRegistry:
    """The registry of a second arbora with the same fleet file."""
    entries = configured_registrations(tmp_path / "mcp_config.json")
    other = _registry(engine, ConfiguredView(entries))
    other.load()
    return other


def test_one_check_reads_one_record(tmp_path: Path) -> None:
    engine, _known, registry = _records(tmp_path, "late")
    asked: list[Any] = []
    real = engine.query_cypher

    def query(text: str, params: Any = None) -> Any:
        asked.append(params)
        return real(text, params)

    engine.query_cypher = query
    registry.get("one")
    assert asked == [{"name": "one"}]


def _gone(engine: Any, _tmp: Path) -> None:
    del engine.nodes[registration_node("late")]


def _unreadable(engine: Any, _tmp: Path) -> None:
    engine.nodes[registration_node("late")]["body_json"] = "{"


def _empty(engine: Any, _tmp: Path) -> None:
    engine.nodes[registration_node("late")]["body_json"] = None


def _removed(engine: Any, tmp_path: Path) -> None:
    _other_process(engine, tmp_path).set_desired("late", "removed", actor="op")


@pytest.mark.parametrize("change", [_gone, _unreadable, _empty, _removed])
def test_a_record_that_is_no_longer_there_ends_its_server(
    tmp_path: Path, change: Callable[[Any, Path], None]
) -> None:
    engine, view, registry = _records(tmp_path, "late")
    assert view.get("late") is not None
    change(engine, tmp_path)
    assert registry.get("late") is None
    assert "late" not in {item.name for item in view.snapshot()}


def test_an_unreadable_record_switches_a_server_of_the_file_off(
    tmp_path: Path,
) -> None:
    engine, view, registry = _records(tmp_path)
    engine.nodes[registration_node("one")]["body_json"] = "{"
    found = registry.get("one")
    assert found is not None and found.desired == "disabled"
    one_by_one = {r.name: r for r in view.snapshot()}
    registry.load()
    assert {r.name: r for r in view.snapshot()} == one_by_one


def test_a_record_whose_entry_left_the_file_is_not_found(tmp_path: Path) -> None:
    engine, _known, _first = _records(tmp_path)
    view = _view(tmp_path, two=INSIDE)
    registry = _registry(engine, view)
    assert registry.get("one") is None and view.gone == {"one"}
    assert registry.get("two") is not None


def _disable(other: ConfiguredRegistry) -> None:
    other.set_desired("wiper", "disabled", actor="op")


def _withdraw(other: ConfiguredRegistry) -> None:
    other.set_desired("wiper", "removed", actor="op")


def _fail_the_release(other: ConfiguredRegistry) -> None:
    now = other._require("wiper")
    failed = now.model_copy(
        update={"proof_failed": "RELEASE_MISMATCH", "revision": now.revision + 1}
    )
    other._swap(now, failed, "release-check")


@pytest.mark.usefixtures("stdio_fleet_authority")
@pytest.mark.parametrize("change", [None, _disable, _withdraw, _fail_the_release])
async def test_a_change_between_two_checks_of_one_open_approval_counts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    change: Callable[[ConfiguredRegistry], None] | None,
) -> None:
    """Another process changes the server while arbora asks who approved the call."""
    host = await Host(tmp_path, monkeypatch, {"wiper": _child(tmp_path)}).start()
    engine = FakeEngine()
    registry = _registry(engine, host.view)
    registry.set_desired("wiper", "enabled", actor="op")
    checks: list[Any] = []

    async def registration(name: str) -> Any:
        checks.append(await asyncio.to_thread(registry.get, name))
        return checks[-1]

    async def approved(_plan: Any) -> Any:
        if change is not None:
            other = _registry(
                engine, ConfiguredView(host.view.configured, writer=Writer.OPERATOR)
            )
            other.load()
            change(other)
        return host.approval

    host.vouchers.registration, host.vouchers.approved = registration, approved
    code = _code(await host.call())
    if change is None:
        assert code == "" and host.done() == ["/file-1"]
        assert len(checks) > 2 and all(one is checks[0] for one in checks)
    else:
        assert code == "APPROVAL_REQUIRED" and len(checks) == 3
        assert not host.made and host.done() == []
    install_registry_view(None)
