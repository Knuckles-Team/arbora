"""Whose system a connected server works at (ARBORA-FLEET-R101.58)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from arbora.access.shown_names import SHOWN_NAMES
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import fleet_server_system as ops
from arbora.api.registry import Confirm, PrincipalRule
from arbora.fleet.server_admin import install_server_admin
from arbora.fleet.server_registry import (
    ServerRegistration,
    ServerRegistryView,
    registry_view,
)
from arbora.fleet.server_report import class_row
from arbora.fleet.whose_system import own_hosts, whose_system
from arbora.mcp_server.fleet_composition import LateServerAdmin
from tests.fleet.external_support import FakeEngine
from tests.fleet.test_configured_fleet import INSIDE, _registry, _view
from tests.fleet.test_external_servers import _admin, _reg

pytestmark = pytest.mark.spec("ARBORA-FLEET-R101.58")

OP = ops.operations()[0]


class _Declared:
    """The accepted declaration of one connector, or a claim that nobody accepted."""

    def __init__(self, body: Any, *, accepted: bool = True) -> None:
        self._body, self._accepted = body, accepted

    def deployed_pack(self, _server: str) -> Any:
        return object() if self._accepted else None

    def declaration_of(self, _server: str) -> Any:
        return self._body


def _seen() -> ServerRegistryView:
    view = registry_view()
    assert view is not None
    return view


def _record() -> ServerRegistration:
    found = _seen().get("ext")
    assert found is not None
    return found


def _settings(**required: bool) -> dict[str, Any]:
    rows = [{"name": name, "required": must} for name, must in required.items()]
    return {"profile": {"settings": rows}}


SEARCH = {"capabilities": [{"id": "web.search", "tool": "look"}]}
NEEDS = _settings(CRM_URL=True, CRM_TIMEOUT=False)
MAY = _settings(CRM_TOKEN=False)


@pytest.mark.parametrize(
    ("body", "system", "why"),
    [
        (NEEDS, "own", "CRM_URL"),
        ({**NEEDS, **SEARCH}, "outside", "web.search"),
        (MAY, "unknown", "nothing says"),
        (_settings(CRM_TIMEOUT=True), "unknown", "nothing says"),
        ({}, "unknown", "nothing says"),
        ({"profile": "own", "capabilities": "none"}, "unknown", "nothing says"),
        ({"profile": {"settings": [1, {"required": True}]}}, "unknown", "nothing"),
    ],
)
def test_the_declaration_says_whose_system_it_is(
    registry: Any, body: Any, system: str, why: str
) -> None:
    registry.register(_reg(), actor="usr:admin")
    _seen().declarations = _Declared(body)
    mark = whose_system("ext")
    assert (mark.system, mark.own) == (system, system == "own") and why in mark.why


def test_a_claim_that_nobody_accepted_makes_no_own_system(registry: Any) -> None:
    registry.register(_reg(), actor="usr:admin")
    _seen().declarations = _Declared(NEEDS, accepted=False)
    assert not whose_system("ext").own and not whose_system("absent").own


def test_only_a_needed_address_makes_an_own_system(registry: Any) -> None:
    """A search of public data needs a key too, and has a default for its address."""
    given = {"CRM_URL": "https://api.example.test", "CRM_TOKEN": "env://CRM_TOKEN"}
    entry = _reg("ext", transport="stdio", command="crm", url="", env=given)
    _seen().put(entry.model_copy(update={"kind": "connector"}))
    for settings in ({"CRM_TOKEN": True}, {"CRM_TOKEN": True, "CRM_URL": False}):
        _seen().declarations = _Declared(_settings(**settings))
        mark = whose_system("ext")
        assert mark.system == "unknown" and "an account at a provider" in mark.why
        assert own_hosts() == frozenset()


def test_the_own_hosts_are_those_that_arbora_gives_to_own_connectors(
    registry: Any,
) -> None:
    env = {"CRM_URL": "https://crm.example.test:8443/api", "CRM_KEY_URL": "env://K"}
    entry = _reg("ext", transport="stdio", command="crm", url="", env=env)
    _seen().put(entry.model_copy(update={"kind": "connector"}))
    _seen().declarations = _Declared(NEEDS)
    assert own_hosts() == {"crm.example.test"}
    outside = entry.model_copy(update={"system": "outside"})
    _seen().put(outside)
    assert own_hosts() == frozenset()


def _context() -> Any:
    caller = SimpleNamespace(principal="usr:admin", engine_claims={})
    return SimpleNamespace(caller=caller, services={"server_admin": LateServerAdmin()})


async def _set(system: str, replaces: str) -> Any:
    given = ops.FleetSetSystemParams.model_validate(
        {"name": "ext", "system": system, "replaces": replaces}
    )
    params = given.model_dump()
    return (await ops.handle_fleet_server_set_system(_context(), params, OP))["value"]


@pytest.fixture
def served(registry: Any) -> Any:
    """The registration service as the served process binds it."""
    admin, _mux = _admin(registry)
    install_server_admin(admin)
    yield registry
    install_server_admin(None)


@pytest.mark.asyncio
async def test_an_administrator_sets_the_mark_and_takes_it_back(served: Any) -> None:
    served.register(_reg(), actor="usr:admin")
    done = await _set("own", "unknown")
    told = {"why": "an administrator set it", "set_by_a_person": True}
    assert done == {"name": "ext", "system": {"mark": "own", **told}}
    assert class_row("ext", {})["system"] == done["system"]
    with pytest.raises(OperationRefused) as refused:
        await _set("outside", "unknown")
    assert refused.value.code == "CONFLICT"
    assert (await _set("declared", "own"))["system"]["mark"] == "unknown"


@pytest.mark.asyncio
async def test_the_mark_ends_with_the_address_it_was_set_at(served: Any) -> None:
    served.register(_reg(), actor="usr:admin")
    await _set("own", "unknown")
    served.update("ext", {"env": {}}, actor="usr:admin")
    assert whose_system("ext").own
    served.update("ext", {"url": "http://127.0.0.1:10/mcp"}, actor="usr:admin")
    assert not whose_system("ext").own


def _marks(registry: Any) -> tuple[Any, ...]:
    registry.load()
    found = _record()
    return found.system, found.readers


@pytest.mark.spec("ARBORA-OPS-R020.6.11")
def test_a_server_of_the_fleet_file_keeps_its_mark_and_its_readers(
    tmp_path: Any,
) -> None:
    """Also after the next read of the engine; another address in the file ends both."""
    engine = FakeEngine()
    registry = _registry(engine, _view(tmp_path, ext=INSIDE))
    registry.load()
    now = _record().revision
    first = registry.set_system("ext", "own", revision=now, actor="usr:admin")
    registry.set_readers(
        "ext", ("everybody",), revision=first.revision, actor="usr:admin"
    )
    assert _marks(registry) == ("own", ("everybody",))
    again = _registry(engine, _view(tmp_path, ext=INSIDE))
    assert _marks(again) == ("own", ("everybody",))
    moved = _registry(engine, _view(tmp_path, ext={"url": "http://other-mcp:1/mcp"}))
    assert _marks(moved) == ("", ())


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-OPS-R020.6.11")
async def test_the_served_process_reaches_the_readers_of_a_server(served: Any) -> None:
    served.register(_reg(), actor="usr:admin")
    late = LateServerAdmin()
    record = await late.registration("ext")
    caller = SimpleNamespace(principal="usr:admin")
    done = await late.set_readers(
        caller, "ext", ("everybody",), revision=record.revision
    )
    assert done == ("everybody",) == _record().readers


def test_only_a_person_with_a_plan_that_shows_both_marks_sets_it() -> None:
    assert OP.confirm is Confirm.PLAN
    assert OP.principals is PrincipalRule.HUMAN_UNDELEGATED
    assert OP.scopes == frozenset({"fleet:control"})
    assert SHOWN_NAMES[OP.id] == frozenset({"name", "system", "replaces"})
