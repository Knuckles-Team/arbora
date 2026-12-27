"""Boot a real ``arbora`` process with a standing authorization (ARBORA-OPS-R867.3).

A program that no person watches writes without a confirmation, because the operator has
granted exactly this operation to it. The real engine closes the audit reservation of such a
call, and without a valid grant nothing is written.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from tests.test_real_boot import (
    AUDIENCE,
    POLICY_VERSION,
    PROCESS_SUBJECT,
    ROLES,
    TENANT,
    TENANT_GRAPH,
    _booted_stack,
    pytestmark,
)

__all__ = ["pytestmark"]

OPERATION = "memory.write"
#: The watching program, which has a standing permission of its own.
GRANT = {"id": "boot-watcher", "op": OPERATION, "principal": PROCESS_SUBJECT}


def _write_grants(config_dir: Path, rows: list[dict[str, str]]) -> None:
    (config_dir / "standing_authorizations.json").write_text(
        json.dumps({"authorizations": rows}), encoding="utf-8"
    )


async def _audit(
    stack: dict[str, Any], operation: str = OPERATION
) -> list[dict[str, str]]:
    """The fields of each engine audit record of the operation, oldest first."""
    from medulla import MedullaClient

    roles = [*ROLES, "audit:operator"]
    client = await MedullaClient.connect(
        socket_path=stack["socket_path"],
        auth_secret=stack["secret"],
        graph_name=TENANT_GRAPH,
        verified_context={
            "principal": PROCESS_SUBJECT,
            "tenant": TENANT,
            "audience": AUDIENCE,
            "agent_id": PROCESS_SUBJECT,
            "roles": roles,
            "scopes": roles,
            "policy_version": POLICY_VERSION,
            "delegation": [],
        },
    )
    try:
        page = await client.admin.audit_list(chain="graph", op=operation)
    finally:
        await client.close()
    return [
        dict(
            part.split("=", 1)
            for part in record["event_line"].split("|")
            if "=" in part
        )
        for record in page["records"]
    ]


def _write(stack: dict[str, Any], text: str, key: str) -> Any:
    import httpx

    return httpx.post(
        f"{stack['base_url']}/api/v1/ops/{OPERATION}",
        json={"namespace": "watcher", "key": key, "value": {"text": text}},
        headers={
            "Authorization": f"Bearer {stack['service_token']}",
            "Idempotency-Key": key,
        },
        timeout=60,
    )


@pytest.fixture(scope="module")
def stack() -> Iterator[dict[str, Any]]:
    config_dirs: list[Path] = []

    def grant(setup: dict[str, Any]) -> None:
        # The provisioning step: one operation, one declared caller.
        config_dirs.append(setup["config_dir"])
        _write_grants(setup["config_dir"], [GRANT])

    with _booted_stack(before_serve=grant) as booted:
        booted["config_dir"] = config_dirs[0]
        yield booted


def _written(stack: dict[str, Any]) -> Any:
    response = _write(stack, "disk full", "boot-granted")
    assert response.status_code == 200, f"{response.text}\n{stack['logs']()}"
    return response.json()["result"]["value"]


@pytest.mark.spec("ARBORA-OPS-R867.3")
def test_a_granted_write_runs_once_and_closes_its_audit_record(
    stack: dict[str, Any],
) -> None:
    audited = len(asyncio.run(_audit(stack)))
    first, again = _written(stack), _written(stack)
    # The same key again answers the recorded result: the engine's own version of the
    # entry is that of one write.
    assert first == again
    assert first["version"] == 1, first
    # Each request has its own closed record.
    records = asyncio.run(_audit(stack))[audited:]
    assert [record["status"] for record in records] == ["reserved", "ok"] * 2


@pytest.mark.spec("ARBORA-OPS-R867.3")
@pytest.mark.parametrize(
    "rows",
    [
        [],
        [{**GRANT, "principal": "someone-else"}],
        [GRANT, {**GRANT, "op": "fleet.call"}],
    ],
    ids=["removed", "another caller", "invalid file"],
)
def test_without_a_valid_grant_nothing_is_written(
    stack: dict[str, Any], rows: list[dict[str, str]], request: pytest.FixtureRequest
) -> None:
    # One key per case: a key that already named another text is a conflict.
    key = f"boot-refused-{request.node.callspec.id.replace(' ', '-')}"
    _write_grants(stack["config_dir"], rows)
    try:
        refused = _write(stack, "refused", key)
    finally:
        _write_grants(stack["config_dir"], [GRANT])
    assert refused.json()["error"]["code"] == "CONFIRMATION_REQUIRED", refused.text
    # The restored grant counts again at the next call, under the same key.
    again = _write(stack, "refused", key)
    assert again.status_code == 200, f"{again.text}\n{stack['logs']()}"
