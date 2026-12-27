"""A run on a served arbora keeps the secrets of its calls out of every record (R022.5).

The model of the test repeats in its reply what the tool answered, so the secret comes back
in the last text of the run as well.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from typing import Any

import httpx
import pytest

from tests import test_real_boot
from tests._boot_model import TOOL_CALL_TRIGGER
from tests._boot_secret_connector import DOOR, SAFE
from tests.test_real_boot import (
    CONNECTOR,
    FIXTURES,
    _boot_message,
    _booted_stack,
    _post_op,
    pytestmark,
)
from tests.test_real_boot_second_try import _agents_published

__all__ = ["pytestmark"]

SECRETS = ("_boot_secret_connector.py", *FIXTURES[0][1:])


@pytest.fixture(scope="module")
def booted() -> Iterator[dict[str, Any]]:
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(test_real_boot, "FIXTURES", (SECRETS, *FIXTURES[1:]))
        with _booted_stack(signer_grants=("tenant:boot",)) as stack:
            _agents_published(stack)
            yield stack


def _run(stack: dict[str, Any], tool: str, **arguments: str) -> tuple[str, str]:
    """The events of a run that calls ``tool``, and its task as it is read afterwards."""
    params = {"server": CONNECTOR, "tool": tool, "arguments": arguments}
    given = {"op": "fleet.call", "params": params, "idempotency_key": uuid.uuid4().hex}
    order = {"tool": "act", "with": given}
    message = _boot_message(f"{TOOL_CALL_TRIGGER} {json.dumps(order)}")
    key = uuid.uuid4().hex
    bearer = {"Authorization": f"Bearer {stack['token']}", "Idempotency-Key": key}
    body = {"jsonrpc": "2.0", "id": key, "method": "message/stream"}
    events = httpx.post(
        f"{stack['base_url']}/a2a",
        json={**body, "params": {"message": message}},
        headers=bearer,
        timeout=120,
    ).text
    lines = [line[6:] for line in events.splitlines() if line.startswith("data: ")]
    assert lines, events
    run = json.loads(lines[0])["result"]
    read = httpx.post(
        f"{stack['base_url']}/api/v1/ops/agents.tasks.get",
        json={"task_id": run.get("taskId") or run["id"], "view": "protocol"},
        headers=bearer,
        timeout=60,
    )
    assert read.status_code == 200, read.text
    return events, read.text


def test_a_password_in_an_answer_is_in_no_event_no_task_and_no_log(
    booted: dict[str, Any],
) -> None:
    events, task = _run(booted, "door", room="kitchen")
    assert "The tool said" in events and "The door of the kitchen opens" in events
    assert "tool-result" in events and "REDACTED_SECRET" in events
    for place in (events, task, booted["logs"]()):
        assert DOOR not in place


@pytest.mark.spec("ARBORA-A2A-R022.5.1")
def test_nothing_of_a_system_that_holds_secrets_is_shown(
    booted: dict[str, Any],
) -> None:
    events, task = _run(booted, "safe", drawer="upper left drawer")
    assert '"toolName":"run_code"' in events
    record = _record_of(booted, json.loads(task))
    for place in (events, task, json.dumps(record), booted["logs"]()):
        assert SAFE not in place
    # The task shows the message of the person, who named the drawer themselves.
    assert "upper left drawer" not in events + json.dumps(record)
    assert len(record) == 1, record
    shown = {name: record[0][name] for name in ("op", "server", "tool", "outcome")}
    wanted = {"op": "fleet.call", "server": CONNECTOR, "tool": "safe", "outcome": "ok"}
    assert shown == wanted, record


def _record_of(stack: dict[str, Any], task: dict[str, Any]) -> list[dict[str, Any]]:
    """The kept calls of the run that works on ``task``."""
    shown = task["result"]["value"]
    run = shown["metadata"]["arbora"]["runId"]
    params = {"task_id": shown["id"], "run_id": run}
    return list(_post_op(stack, "runs.calls", params)["result"]["calls"])
