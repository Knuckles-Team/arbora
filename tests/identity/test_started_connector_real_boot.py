"""A connector that arbora starts itself acts on the approval of a person (FLEET-R103.5).

An installation with sign-in starts a command only when its operator allows that, and an
administrator approved exactly this command.
"""

from __future__ import annotations

import contextlib
import json
import secrets
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from tests import test_real_boot as real_boot
from tests.identity.test_console_confirm_real_boot import _done
from tests.identity.test_host_commands_real_boot import run_command
from tests.identity.test_provider_sign_in_real_boot import (
    call,
    confirm,
    enter,
    installation,
)
from tests.identity.test_restart_real_boot import _kill
from tests.identity.test_sessions_end_real_boot import _is_up
from tests.test_real_boot import HEAVY_BOOT_TEST_TIMEOUT_S, _wait

pytestmark = [
    pytest.mark.real_boot,
    pytest.mark.timeout(HEAVY_BOOT_TEST_TIMEOUT_S),
    pytest.mark.spec("ARBORA-FLEET-R103.5"),
]
#: A connector without an identity of its own, which believes only arbora's voucher.
STARTED = "wiper"


@contextlib.contextmanager
def _house(effects: Path) -> Iterator[tuple[Any, ...]]:
    started = {
        "command": sys.executable,
        "args": [str(Path(__file__).parents[1] / "_voucher_connector.py")],
        "env": {"EFFECTS": str(effects)},
        "readers": ["everybody"],
        "writers": ["everybody"],
    }
    settings: dict[str, Any] = {
        "ARBORA_REQUIRED_CLAIM": "groups=staff",
        "MCP_STDIO_PROHIBITED": "false",
        "AUTH_APPROVAL_CLIENTS": '["web"]',
    }
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(real_boot, "MORE_SERVERS", {STARTED: started})
        with installation(**settings) as (stack, env, provider, browser):
            code, out = run_command(env, "setup")
            assert code == 0, out
            root = enter(provider, browser, "root", groups=["it", "staff"])
            ada = enter(provider, browser, "ada", groups=["staff"])
            yield stack, provider, root, ada


def _wipe(path: str) -> dict[str, Any]:
    params = {"server": STARTED, "tool": "wipe", "arguments": {"path": path}}
    return {**params, "require_plan": True}


def _row(person: Any) -> dict[str, Any]:
    status, answer = call(person, "fleet.servers", {})
    rows = answer["result"]["value"]["servers"] if status == 200 else []
    return next((row for row in rows if row["name"] == STARTED), {})


def _sent(person: Any, path: str, plan: str) -> Any:
    headers = {"Idempotency-Key": secrets.token_hex(8), "Arbora-Plan-Ref": plan}
    where = "/api/v1/ops/fleet.call"
    return person.send("POST", where, json=_wipe(path), headers=headers)


def _planned(person: Any, path: str) -> str:
    """The plan of the call, once arbora has read the connector that it started."""
    plans: list[str] = []

    def held() -> bool:
        answer = call(person, "fleet.call", _wipe(path))[1]
        plans.append((answer.get("error") or {}).get("details", {}).get("plan_ref", ""))
        return bool(plans[-1])

    _wait(held, timeout=120, what="the first read of the connector")
    return plans[-1]


def _approves(person: Any, approval_id: str) -> None:
    """Another person than the one who asked reads the question and says yes."""
    item = call(person, "approvals.get", {"approval_id": approval_id})[1]["result"][
        "item"
    ]
    assert item["action_class"] == f"fleet.call:{STARTED}:wipe", item
    assert "/one" not in item["request"]["arguments"], item
    decision = {"approval_id": approval_id, "decision": "approved"}
    decision |= {"plan_digest": item["plan_digest"], "reason": "checked"}
    status, answer = confirm(person, "approvals.decide", decision)
    assert status == 200, answer


def test_a_started_connector_believes_the_approval_of_the_other_person(
    tmp_path: Path,
) -> None:
    """Without the approval nothing happens; with it the connector does it once."""
    effects = tmp_path / "effects"
    effects.touch()
    with _house(effects) as (stack, provider, root, ada):
        _wait(lambda: bool(_row(root)), timeout=120, what="the server registry")
        # The file of this test is writable for arbora, so it approves no command.
        step = _row(root)["approve_endpoint"]
        assert _row(root)["reachable"] is False
        _done(provider, root, step["op"], step["params"])

        plan = _planned(ada, "/one")
        waits = _sent(ada, "/one", plan).json()["error"]
        assert waits["code"] == "APPROVAL_REQUIRED", json.dumps(waits)
        _approves(root, waits["details"]["approval_id"])
        assert effects.read_text() == ""
        changed = _sent(ada, "/two", plan).json()["error"]
        assert changed["code"] == "PLAN_MISMATCH", changed
        # Arbora dies after the refusal; the approval of the right call still counts.
        stack["restart_arbora"](_kill)
        _wait(lambda: _is_up(ada), timeout=120, what="the web interface")
        _planned(ada, "/look")

        done = _sent(ada, "/one", plan)
        assert done.status_code == 200 and "wiped" in done.text, done.text
        again = _sent(ada, "/one", plan)
        assert again.json()["result"]["already_done"] is True, again.text
        assert effects.read_text().split() == ["/one"]
