"""A standing authorization lifts one cold-engine hold for one caller (ARBORA-OPS-R867.3)."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.invoke.pipeline import _standing_clears
from arbora.api.invoke.standing_authorization import (
    StandingAuthorizationError,
    load_standing_authorizations,
)
from arbora.api.ops.registry_factory import get_registry
from arbora.security.operation_result import OpError

ROW = {"id": "monitoring-alert", "op": "messaging.alert", "principal": "svc-monitor"}


def _write(path: Path, rows: list[dict[str, Any]]) -> None:
    path.write_text(json.dumps({"authorizations": rows}), encoding="utf-8")


def _destructive_op() -> str:
    from arbora.api.registry import Effect

    return next(o.id for o in get_registry() if o.effect is Effect.DESTRUCTIVE)


def _call(standing: Any, principal: str, op: str = "messaging.alert") -> Any:
    return SimpleNamespace(
        services=SimpleNamespace(standing=standing),
        op=SimpleNamespace(id=op),
        caller=SimpleNamespace(principal=principal),
        admission_evidence={},
    )


def _hold(cause: str | None = "uncalibrated") -> OpError:
    details = {"reason": "autonomy_require_confirmation"}
    if cause:
        details["cause"] = cause
    return OpError("CONFIRMATION_REQUIRED", details)


@pytest.mark.spec("ARBORA-OPS-R867.3")
def test_a_grant_lifts_the_uncalibrated_hold_for_its_exact_caller_and_is_audited(
    tmp_path: Path,
) -> None:
    path = tmp_path / "standing.json"
    _write(path, [ROW])
    standing = load_standing_authorizations(get_registry(), path=path)
    call = _call(standing, "svc-monitor")
    assert _standing_clears(call, _hold()) is None
    assert call.admission_evidence == {"standing_authorization": "monitoring-alert"}


@pytest.mark.spec("ARBORA-OPS-R867.3")
def test_a_grant_clears_nothing_else(tmp_path: Path) -> None:
    path = tmp_path / "standing.json"
    _write(path, [ROW])
    standing = load_standing_authorizations(get_registry(), path=path)
    other = _call(standing, "someone-else")
    assert _standing_clears(other, _hold()) is not None
    assert other.admission_evidence == {}
    wrong_op = _call(standing, "svc-monitor", op="fleet.server.register")
    assert _standing_clears(wrong_op, _hold()) is not None
    decided = _call(standing, "svc-monitor")
    assert _standing_clears(decided, _hold(cause=None)) is not None
    assert _standing_clears(_call(None, "svc-monitor"), _hold()) is not None
    assert _standing_clears(decided, None) is None


@pytest.mark.spec("ARBORA-OPS-R867.3")
@pytest.mark.parametrize(
    "row",
    [
        {**ROW, "op": "no.such.operation"},
        {**ROW, "principal": "svc-*"},
        {**ROW, "principal": ""},
        {"id": "x", "op": "messaging.alert"},
        {**ROW, "extra": "field"},
    ],
)
def test_an_invalid_row_refuses_the_start(tmp_path: Path, row: dict[str, Any]) -> None:
    path = tmp_path / "standing.json"
    _write(path, [row])
    with pytest.raises(StandingAuthorizationError):
        load_standing_authorizations(get_registry(), path=path)


@pytest.mark.spec("ARBORA-OPS-R867.3")
def test_only_an_ordinary_write_may_be_granted(tmp_path: Path) -> None:
    path = tmp_path / "standing.json"
    _write(path, [{**ROW, "op": _destructive_op()}])
    with pytest.raises(StandingAuthorizationError):
        load_standing_authorizations(get_registry(), path=path)


@pytest.mark.spec("ARBORA-OPS-R867.3")
def test_a_connector_call_cannot_be_granted(tmp_path: Path) -> None:
    path = tmp_path / "standing.json"
    _write(path, [ROW, {**ROW, "id": "every-tool", "op": "fleet.call"}])
    with pytest.raises(StandingAuthorizationError) as refused:
        load_standing_authorizations(get_registry(), path=path)
    assert str(path) in refused.value.detail
    assert "row 2 (every-tool): fleet.call" in refused.value.detail
    assert "remove the row" in refused.value.detail
    # A row added while the host runs revokes every grant of the file.
    _write(path, [ROW])
    standing = load_standing_authorizations(get_registry(), path=path)
    assert standing.grant_for("messaging.alert", "svc-monitor") is not None
    _write(path, [ROW, {**ROW, "id": "every-tool", "op": "fleet.call"}])
    assert standing.grant_for("fleet.call", "svc-monitor") is None
    assert standing.grant_for("messaging.alert", "svc-monitor") is None


@pytest.mark.spec("ARBORA-OPS-R867.3")
def test_a_refusal_names_the_file_and_the_row_at_the_start_and_at_run_time(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    path = tmp_path / "standing.json"
    _write(path, [ROW, {"op": "messaging.alert"}])
    with pytest.raises(StandingAuthorizationError, match=r"row 2: ") as refused:
        load_standing_authorizations(get_registry(), path=path)
    assert str(path) in refused.value.detail
    path.write_text("not json", encoding="utf-8")
    with pytest.raises(StandingAuthorizationError) as unreadable:
        load_standing_authorizations(get_registry(), path=path)
    assert str(path) in unreadable.value.detail
    _write(path, [ROW])
    standing = load_standing_authorizations(get_registry(), path=path)
    _write(path, [{**ROW, "id": "every-tool", "op": "fleet.call"}])
    assert standing.grant_for("messaging.alert", "svc-monitor") is None
    assert str(path) in caplog.text
    assert "row 1 (every-tool)" in caplog.text


@pytest.mark.spec("ARBORA-OPS-R867.3")
def test_removing_a_row_or_breaking_the_file_revokes_at_the_next_call(
    tmp_path: Path,
) -> None:
    path = tmp_path / "standing.json"
    _write(path, [ROW])
    standing = load_standing_authorizations(get_registry(), path=path)
    assert standing.grant_for("messaging.alert", "svc-monitor") is not None
    _write(path, [])
    assert standing.grant_for("messaging.alert", "svc-monitor") is None
    _write(path, [ROW])
    assert standing.grant_for("messaging.alert", "svc-monitor") is not None
    path.write_text("not json", encoding="utf-8")
    assert standing.grant_for("messaging.alert", "svc-monitor") is None


@pytest.mark.spec("ARBORA-OPS-R867.3")
def test_no_file_grants_nothing(tmp_path: Path) -> None:
    standing = load_standing_authorizations(get_registry(), path=tmp_path / "none.json")
    assert standing.grant_for("messaging.alert", "svc-monitor") is None
