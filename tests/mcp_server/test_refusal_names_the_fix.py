"""A refusal names the exact fix: shape, missing, unknown, valid values (ARBORA-FLEET-R092.2)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from arbora.api.invoke.refusal_fix import FIX_CODES, fix_details
from arbora.api.ops.registry_factory import get_registry
from tests.api._inventory_support import write_inventory
from tests.api._loopback_engine import loopback  # noqa: F401
from tests.test_served_operation_api import served  # noqa: F401

MOVE = "inventory.endpoints.transition"
DIGEST = "sha256:" + "0" * 64


@pytest.fixture
def engine(
    loopback: Any,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Any:
    monkeypatch.setenv("INFRA_INVENTORY_PATH", str(write_inventory(tmp_path)))
    loopback.serve({}, "ops:read", "fleet:control")
    return loopback


def _error(response: Any) -> dict[str, Any]:
    body = response.json()
    assert body["error"], response.text
    return body["error"]


@pytest.mark.spec("ARBORA-FLEET-R092.2")
def test_missing_misplaced_and_enum_refusals_carry_the_fix(engine: Any) -> None:
    base = {"host": "host-a", "service": "embed-main", "inventory_digest": DIGEST}

    missing = _error(engine.call(MOVE, base, "k1"))
    assert missing["code"] == "INVALID_ARGUMENT"
    details = missing["details"]
    assert details["missing"] == ["event"]
    assert details["expected_shape"]["event"] == {"type": "string", "required": True}
    assert details["example"]["arguments"]["op"] == MOVE
    assert "drain" in details["valid_values"]["event"]

    unknown = _error(engine.call(MOVE, {**base, "event": "drain", "hots": "x"}, "k2"))
    assert unknown["details"]["unknown"] == [{"field": "hots", "closest": "host"}]

    misplaced = _error(
        engine.call(
            MOVE, {**base, "event": "drain", "plan_ref": "SENTINEL9", "op": MOVE}, "k3"
        )
    )
    assert sorted(misplaced["details"]["misplaced"]) == ["op", "plan_ref"]
    assert "SENTINEL9" not in str(misplaced["details"])  # no input value is echoed

    bad_enum = _error(engine.call(MOVE, {**base, "event": "explode"}, "k4"))
    assert (
        bad_enum["details"]["valid_values"]["event"] == details["valid_values"]["event"]
    )

    mismatch = _error(
        engine.call(MOVE, {**base, "event": "drain"}, "k5", "arbora_plan:" + "0" * 48)
    )
    assert mismatch["code"] == "PLAN_MISMATCH"
    assert mismatch["details"]["example"]["arguments"]["op"] == MOVE


@pytest.mark.spec("ARBORA-FLEET-R092.2")
def test_the_fix_is_built_from_the_schema_for_every_op_shape() -> None:
    assert {"INVALID_ARGUMENT", "SCOPE_REQUIRED", "PLAN_MISMATCH"} == set(FIX_CODES)
    registry = get_registry()
    engine_op = registry.get("eg.graph.GetNodesByLabel")
    fix = fix_details(engine_op, {"lable": "Agent"})
    assert fix["missing"] == ["label", "limit"]
    assert fix["unknown"] == [{"field": "lable", "closest": "label"}]
    assert fix["example"]["arguments"]["params"]["label"] == "example"
    assert fix["expected_shape"]["limit"]["required"] is True
