"""One list says what a server of the fleet file can have (ARBORA-FLEET-R101.60)."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from arbora.api.ops.fleet import FleetServerRegisterParams, FleetServerUpdateParams
from arbora.fleet.configured_fleet import (
    ConfiguredView,
    configured_registrations,
    refused_entries,
)
from arbora.fleet.entry_fields import CONNECTION_FIELDS, ENTRY_FIELDS
from arbora.fleet.multiplexer import _ENGINE_CONFIG_FIELDS
from arbora.fleet.server_registry import install_registry_view
from tests.fleet.external_support import FakeEngine
from tests.fleet.test_configured_fleet import NOTES, PROVIDER, _file, _registry

pytestmark = pytest.mark.spec("ARBORA-FLEET-R101.60")

INSIDE = {"url": "http://notes-mcp:8000/mcp"}
LOGIN = {**NOTES, "kind": "connector", "oauth_provider": PROVIDER}
#: A value of each connection field that is not what arbora takes without it.
GIVEN: dict[str, Any] = {
    "timeout": 31,
    "initialization_timeout": 32,
    "probe_timeout": 33,
    "call_timeout": 34.5,
    "queue_timeout": 35,
    "max_concurrency": 3,
    "breaker_threshold": 4,
    "pool_size": 2,
    "prefix": "nt",
    "enabledTools": ["read*"],
    "disabledTools": ["write*"],
    "required_scopes": ["notes:use"],
    "holds_secrets": True,
    "readers": ["group:notes"],
    "writers": ["idm:editor"],
    "tls_profile": "inside",
    "tls_profile_ref": "env://NOTES_TLS",
    "requires_actor": True,
    "client_id": "notes-client",
    "forward_credential": True,
    "credential_grant": {"mode": "reuse"},
    "credential_owner": "person:owner",
}


@pytest.fixture(autouse=True)
def _no_view(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("ARBORA_CONFIG_DIR", str(tmp_path))
    yield
    install_registry_view(None)


def _record(engine: FakeEngine) -> dict[str, Any]:
    """The one server record, beside the mark of the first start."""
    [found] = (node for node in engine.nodes.values() if "body_json" in node)
    return found


def _start(path: Path, engine: Any = None, **entries: Any) -> ConfiguredView:
    """What a start of arbora makes of a fleet file."""
    file = _file(path, **entries)
    view = ConfiguredView(configured_registrations(file), refused_entries(file))
    view.replace(())
    install_registry_view(view)
    if engine is not None:
        registry = _registry(engine, view)
        registry.load()
        registry.remember_settings()
    return view


def _config(view: ConfiguredView, name: str = "notes") -> dict[str, Any]:
    found = view.get(name)
    assert found is not None
    return found.child_config()


def test_each_field_has_an_example_here() -> None:
    assert GIVEN.keys() == CONNECTION_FIELDS.keys()
    assert CONNECTION_FIELDS.keys() < _ENGINE_CONFIG_FIELDS
    assert CONNECTION_FIELDS.keys() < ENTRY_FIELDS.keys()


@pytest.mark.parametrize("field", sorted(GIVEN))
def test_each_field_of_the_file_reaches_the_connection(
    field: str, tmp_path: Path
) -> None:
    engine = FakeEngine()
    entry = {**LOGIN, field: GIVEN[field]}
    assert _config(_start(tmp_path, engine, notes=entry))[field] == GIVEN[field]
    # Also beside the record of the start before.
    again = _start(tmp_path, notes=entry)
    _registry(engine, again).load()
    assert _config(again)[field] == GIVEN[field]
    assert not known_missing(again)


def known_missing(view: ConfiguredView) -> tuple[str, ...]:
    found = view.get("notes")
    assert found is not None
    return tuple(found.facts().missing)


@pytest.mark.parametrize(
    ("entry", "named"),
    [
        ({**INSIDE, "disabledTool": ["write"]}, "unknown: disabledTool"),
        ({**INSIDE, "requires_actor": "true"}, "not usable: requires_actor"),
        ({**INSIDE, "disabledTools": "write"}, "not usable: disabledTools"),
        ({**INSIDE, "timeout": True}, "not usable: timeout"),
        ({**INSIDE, "timeout": -1}, "not usable: timeout"),
        ({**INSIDE, "call_timeout": float("inf")}, "not usable: call_timeout"),
        ({**INSIDE, "queue_timeout": float("nan")}, "not usable: queue_timeout"),
        ({**INSIDE, "disabled": "false"}, "not usable: disabled"),
        ({**INSIDE, "kind": "conector"}, "not usable: kind"),
        ({**INSIDE, "credential_mode": "service"}, "unknown: credential_mode"),
        ({**INSIDE, "credential_owner": "person:a"}, "needs oauth_provider"),
        (
            {
                **LOGIN,
                "oauth_provider": {**PROVIDER, "resource_url": "https://b.example/mcp"},
            },
            "resource_url must be the url",
        ),
        (
            {**LOGIN, "oauth_provider": {**PROVIDER, "enabled": "false"}},
            "not usable: oauth_provider.enabled",
        ),
        (
            {
                **LOGIN,
                "oauth_provider": {**PROVIDER, "dynamic_client_registration": "yes"},
            },
            "not usable: oauth_provider.dynamic_client_registration",
        ),
        ({"command": "notes", "requires_actor": True}, "with a url"),
        ({**NOTES, "requires_actor": True}, '"kind": "connector"'),
    ],
)
def test_a_field_that_arbora_can_not_take_stops_this_entry_and_is_named(
    entry: dict[str, Any],
    named: str,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    view = _start(tmp_path, notes=entry, other=INSIDE)
    assert view.get("notes") is None and view.get("other") is not None
    assert named in view.faults["fleet_file:notes"]
    assert "'notes'" in caplog.text and named in caplog.text


def test_a_refused_entry_is_not_served_from_its_old_record(tmp_path: Path) -> None:
    engine = FakeEngine()
    _start(tmp_path, engine, notes=INSIDE)
    _registry(engine, view := _start(tmp_path, notes=INSIDE)).load()
    registry = _registry(engine, view)
    registry.set_desired("notes", "disabled", actor="person:admin")
    registry.set_desired("notes", "enabled", actor="person:admin")
    wrong = _start(tmp_path, notes={**INSIDE, "disabledTool": ["write"]})
    _registry(engine, wrong).load()
    assert wrong.get("notes") is None


def test_a_record_does_not_run_without_the_fields_of_its_lost_entry(
    tmp_path: Path,
) -> None:
    engine = FakeEngine()
    first = _start(tmp_path, engine, notes={**INSIDE, "disabledTools": ["write"]})
    registry = _registry(engine, first)
    registry.set_desired("notes", "disabled", actor="person:admin")
    registry.set_desired("notes", "enabled", actor="person:admin")
    registry.remember_settings()
    body = json.loads(_record(engine)["body_json"])
    assert body["settings"] == ["disabledTools"], "names, and no value"
    lost = _start(tmp_path)
    _registry(engine, lost).load()
    assert known_missing(lost) == ("disabledTools",)


def test_a_field_that_the_file_names_later_is_recorded_too(tmp_path: Path) -> None:
    engine = FakeEngine()
    registry = _registry(engine, _start(tmp_path, engine, notes=INSIDE))
    registry.set_desired("notes", "disabled", actor="person:admin")
    registry.set_desired("notes", "enabled", actor="person:admin")
    _start(tmp_path, engine, notes={**INSIDE, "disabledTools": ["write"]})
    body = json.loads(_record(engine)["body_json"])
    assert body["settings"] == ["disabledTools"]


@pytest.mark.parametrize("params", [FleetServerRegisterParams, FleetServerUpdateParams])
@pytest.mark.parametrize("field", ["credential_owner", "settings", "definitions"])
def test_no_request_names_what_only_the_file_can(params: Any, field: str) -> None:
    given = {"name": "notes", "url": INSIDE["url"], field: ["person:owner"]}
    with pytest.raises(ValidationError, match=field):
        params(**given)


def test_an_owner_that_the_file_does_not_name_is_refused(tmp_path: Path) -> None:
    from arbora.fleet.declared_addresses import undeclared_inputs

    config = {**_config(_start(tmp_path, notes=LOGIN)), "credential_owner": "person:b"}
    assert "credential_owner" in undeclared_inputs(config)
