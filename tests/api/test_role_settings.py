"""An administrator alone sets what role runs follow (ARBORA-OPS-R918.75)."""

from __future__ import annotations

from typing import Any

import pytest

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.model_route import resolve_route
from arbora.api.ops import role_settings
from arbora.api.ops.operator_surface import read_profile
from arbora.api.ops.registry_factory import get_registry
from arbora.security.role_rights import ADMINISTRATOR, EDITOR
from tests.api._lane_double import context, with_process
from tests.api.test_person_records import KeySpace
from tests.security.test_role_rights import classes, operations, rights  # noqa: F401

pytestmark = pytest.mark.spec("ARBORA-OPS-R918.75")
_OPS = {op.id: op for op in role_settings.operations()}
ROUTE = {"local": {"endpoint": "http://model.example/v1"}}


def _arbora(monkeypatch: pytest.MonkeyPatch) -> tuple[Any, KeySpace, KeySpace]:
    """Arbora, the key space of its process, and the one that persons write."""
    process, shared = KeySpace(), KeySpace()
    own = context(shared.client(), monkeypatch)
    return with_process(own, process.client()), process, shared


async def _set(served: Any, record: str, value: Any, version: int) -> Any:
    params = {"record": record, "value": value, "expected_version": version}
    op = _OPS["roles.settings.set"]
    return (await role_settings.handle_role_settings_set(served, params, op))["value"]


async def _get(served: Any, record: str) -> Any:
    op = _OPS["roles.settings.get"]
    answer = await role_settings.handle_role_settings_get(
        served, {"record": record}, op
    )
    return answer["value"]


async def _reachable(_endpoint: str) -> bool:
    return True


async def test_a_role_run_follows_what_the_administrator_set(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    served, process, shared = _arbora(monkeypatch)
    assert await _get(served, "model_route") == {"value": {}, "version": 0}
    assert await resolve_route(served, "role:one", probe=_reachable) is None

    assert (await _set(served, "model_route", ROUTE, 0))["version"] == 1
    assert (await _set(served, "business_profile", {"entity": "one"}, 0))[
        "version"
    ] == 1

    assert await _get(served, "model_route") == {"value": ROUTE, "version": 1}
    route = await resolve_route(served, "role:one", probe=_reachable)
    assert route is not None and route["route"] == "local"
    assert await read_profile(served) == ({"entity": "one"}, 1)
    assert set(process.rows) == {
        ("model.route", "route"),
        ("business.profile", "profile"),
    }
    assert shared.rows == {}


async def test_a_record_in_the_shared_space_is_never_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    served, _process, shared = _arbora(monkeypatch)
    for namespace, key in role_settings.PLACES.values():
        shared.rows[namespace, key] = (b'{"entity": "forged", "local": {}}', 9)

    assert await resolve_route(served, "role:one", probe=_reachable) is None
    with pytest.raises(OperationRefused) as unset:
        await read_profile(served)
    assert unset.value.code == "PROFILE_UNSET"
    assert served.client.sent == []


async def test_a_change_over_another_version_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    served, *_ = _arbora(monkeypatch)
    await _set(served, "model_route", ROUTE, 0)
    with pytest.raises(OperationRefused) as late:
        await _set(served, "model_route", {}, 0)
    assert late.value.code == "REVISION_CONFLICT"
    assert (await _get(served, "model_route"))["value"] == ROUTE

    await _set(served, "model_route", {}, 1)  # an empty value takes it away
    assert await resolve_route(served, "role:one", probe=_reachable) is None


@pytest.mark.parametrize(
    ("record", "value", "field"),
    [
        ("business_profile", {"motto": "x"}, "value.motto"),
        ("model_route", {"locale": {}}, "value.locale"),
        ("model_route", {"local": {"endpoint": "file:///x"}}, "value.local.endpoint"),
        (
            "model_route",
            {"local": {"endpoint": "http://u:p@model.example/v1"}},
            "value.local.endpoint",
        ),
        ("model_route", {"escalation": {"roles": []}}, "value.escalation.policy_id"),
    ],
)
async def test_only_what_a_role_run_reads_can_be_set(
    monkeypatch: pytest.MonkeyPatch, record: str, value: Any, field: str
) -> None:
    served, process, _shared = _arbora(monkeypatch)
    with pytest.raises(OperationRefused) as wrong:
        await _set(served, record, value, 0)
    assert (wrong.value.code, wrong.value.details) == (
        "INVALID_ARGUMENT",
        {"field": field},
    )
    assert process.rows == {}


def test_an_editor_can_not_call_them(rights: Any) -> None:  # noqa: F811
    served = {op.id: op for op in get_registry()}
    for op_id in _OPS:
        scopes = served[op_id].scopes
        assert scopes <= rights[ADMINISTRATOR] and not scopes & rights[EDITOR]
    assert served["roles.settings.set"].principals.value == "human_undelegated"
