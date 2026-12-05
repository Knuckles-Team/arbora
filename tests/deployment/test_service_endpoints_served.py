"""The endpoint lifecycle served through invoke (ARBORA-DEPLOY-R604.7)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from arbora.core.service_endpoints import inventory_digest
from tests.api._inventory_support import write_inventory
from tests.api._loopback_engine import loopback  # noqa: F401
from tests.test_served_operation_api import served  # noqa: F401

CHECK = "inventory.endpoints.check"
MOVE = "inventory.endpoints.transition"


def _params(path: Path, host: str, service: str, event: str) -> dict[str, Any]:
    digest = inventory_digest(path.read_bytes())
    return {
        "host": host,
        "service": service,
        "event": event,
        "inventory_digest": digest,
    }


@pytest.fixture
def served_inventory(
    loopback: Any,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[Any, Path]:
    path = write_inventory(tmp_path)
    monkeypatch.setenv("INFRA_INVENTORY_PATH", str(path))
    loopback.serve({}, "ops:read", "fleet:control")
    return loopback, path


@pytest.mark.spec("ARBORA-DEPLOY-R604")
@pytest.mark.spec("ARBORA-DEPLOY-R604.7")
def test_drain_of_the_only_primary_is_refused_and_nothing_is_written(
    served_inventory: tuple[Any, Path],
) -> None:
    engine, path = served_inventory
    before = path.read_bytes()
    params = _params(path, "host-a", "embed-main", "drain")
    done = engine.confirmed(MOVE, params, "drain-1")
    assert done.json()["error"]["code"] == "ROUTING_RULE_BROKEN", done.text
    assert path.read_bytes() == before


@pytest.mark.spec("ARBORA-DEPLOY-R604.7")
def test_handover_to_a_new_primary_passes_the_check(
    served_inventory: tuple[Any, Path],
) -> None:
    engine, path = served_inventory
    for key, event in (("one", "deploy"), ("two", "verify")):
        params = _params(path, "host-b", "embed-next", event)
        assert engine.value(engine.confirmed(MOVE, params, key))["state"] in {
            "deploying",
            "serving",
        }
    text = path.read_text()
    assert "state: serving" in text.split("embed-next")[1]
    # The operator edits the file by hand: the primary role moves to the new entry.
    old_role = "          role: primary\n"
    assert old_role in text
    text = text.replace(old_role, "", 1)
    marker = "        - name: embed-next\n"
    head, tail = text.split(marker)
    lines = tail.split("\n")
    at = next(i for i, line in enumerate(lines) if "state_since" in line)
    lines[at + 1 : at + 1] = ["          role: primary"]
    path.write_text(head + marker + "\n".join(lines))

    drain = _params(path, "host-a", "embed-main", "drain")
    assert engine.value(engine.confirmed(MOVE, drain, "three"))["state"] == "draining"
    checked = engine.value(engine.call(CHECK, {}, "check-1"))
    assert checked["violations"] == []
    states = {e["service"]: e["state"] for e in checked["entries"]}
    assert states == {"embed-main": "draining", "embed-next": "serving"}


@pytest.mark.spec("ARBORA-DEPLOY-R604.7")
def test_a_replayed_key_runs_no_second_write(
    served_inventory: tuple[Any, Path],
) -> None:
    engine, path = served_inventory
    params = _params(path, "host-b", "embed-next", "deploy")
    plan = engine.preview(MOVE, params, "same-key")
    first = engine.call(MOVE, params, "same-key", plan)
    assert engine.value(first)["state"] == "deploying"
    written = path.read_bytes()
    second = engine.call(MOVE, params, "same-key", plan)
    assert path.read_bytes() == written
    assert second.status_code in {200, 409}, second.text
