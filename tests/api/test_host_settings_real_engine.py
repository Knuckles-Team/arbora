"""Settings, backup and restore of a started arbora ask a person (ARBORA-OPS-R024.5)."""

from __future__ import annotations

import secrets
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from tests.test_real_boot import _booted_stack, _post_op

pytestmark = [
    pytest.mark.real_boot,
    pytest.mark.timeout(600),
    pytest.mark.spec("ARBORA-OPS-R024.5"),
]

ADMIN = ("ops:read", "ops:admin", "admin:backup")
CALLS: dict[str, dict[str, Any]] = {
    "ops.config.set": {"key": "FLEET_PINNED_CAP", "value": 7},
}


@pytest.fixture(scope="module")
def stack() -> Iterator[dict[str, Any]]:
    config: list[Path] = []

    def note(setup: dict[str, Any]) -> None:
        config.append(setup["config_dir"] / "config.json")

    key = {"ARBORA_PLAN_SEAL_KEY_HEX": secrets.token_hex(32)}
    with _booted_stack(
        extra_env=key, extra_token_roles=ADMIN, before_serve=note
    ) as booted:
        booted["config_file"] = config[0]
        yield booted


def _refusal(
    stack: dict[str, Any], op_id: str, params: dict[str, Any], **headers: str
) -> dict[str, Any]:
    answer = httpx.post(
        f"{stack['base_url']}/api/v1/ops/{op_id}",
        json=params,
        headers={
            "Authorization": f"Bearer {stack['token']}",
            "Idempotency-Key": "one-call",
            **headers,
        },
        timeout=60,
    )
    error: dict[str, Any] = answer.json()["error"]
    return error


def test_the_settings_answer_and_say_what_changes_on_the_host(
    stack: dict[str, Any],
) -> None:
    values = _post_op(stack, "ops.config", {})["result"]["value"]["settings"]
    assert values["GRAPH_SERVICE_ENDPOINTS"]
    schema = _post_op(stack, "ops.config", {"view": "schema"})["result"]["value"]
    host_only = {s["key"]: s["set_on_host"] for s in schema["settings"]}
    assert host_only["ARBORA_AUTH_MODE"] is True
    assert host_only["AUTH_JWT_ISSUER"] is True
    assert host_only["CHAT_MODELS"] is True
    assert host_only["FLEET_PINNED_CAP"] is False
    report = _post_op(stack, "ops.doctor", {})["result"]["value"]
    assert report["checks"]


@pytest.mark.parametrize("op_id", sorted(CALLS))
def test_an_administrator_token_never_confirms_by_itself(
    stack: dict[str, Any], op_id: str
) -> None:
    """Each call asks for a person's console page; its plan serves no token."""
    before = stack["config_file"].read_text()
    asked = _refusal(stack, op_id, CALLS[op_id])
    assert asked["code"] == "STEP_UP_REQUIRED", f"{asked['details']}\n{stack['logs']()}"
    plan = {"Arbora-Plan-Ref": asked["details"]["plan_ref"]}
    refused = _refusal(stack, op_id, CALLS[op_id], **plan)
    assert refused["code"] == "PRINCIPAL_NOT_ALLOWED", refused
    assert stack["config_file"].read_text() == before


@pytest.mark.spec("ARBORA-OPS-R931.3")
@pytest.mark.parametrize("op_id", ["ops.backup", "ops.restore"])
def test_backup_and_restore_are_work_on_the_host(
    stack: dict[str, Any], op_id: str
) -> None:
    """No door has them, not even for a caller that holds the right of the engine."""
    answer = httpx.post(
        f"{stack['base_url']}/api/v1/ops/{op_id}",
        json={},
        headers={"Authorization": f"Bearer {stack['token']}"},
        timeout=60,
    )
    assert answer.status_code == 404, answer.text
