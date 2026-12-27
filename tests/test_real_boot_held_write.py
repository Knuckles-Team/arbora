"""Which connector tools ask first on a fresh store (ARBORA-OPS-R867.12).

A served arbora whose engine has no experience with any action. A tool that declares a
read runs at once; a writing tool and one that declares nothing answer with their plan,
over HTTP and at the command line.
"""

from __future__ import annotations

import asyncio
import json
import re
import uuid
from collections.abc import Iterator
from typing import Any

import pytest

from arbora.client import tools_cli
from tests import test_real_boot
from tests.access.test_approval_decision_real_engine import AGENT, Runtime, _prepare
from tests.test_real_boot import (
    CONNECTOR,
    FIXTURES,
    TENANT,
    _booted_stack,
    _wait,
    pytestmark,
)
from tests.test_real_boot_governance import PERSON_ROLES, Door

__all__ = ["pytestmark"]

THREE_TOOLS = ("_boot_three_tools_connector.py", *FIXTURES[0][1:])


@pytest.fixture(scope="module")
def host() -> Iterator[dict[str, Any]]:
    held: dict[str, Any] = {}

    def prepare(value: dict[str, Any]) -> None:
        held["issuer"] = value["issuer"]
        asyncio.run(_prepare(Runtime(value), value["signer_key"]))

    with pytest.MonkeyPatch.context() as patched:
        patched.setattr(test_real_boot, "FIXTURES", (THREE_TOOLS, *FIXTURES[1:]))
        with _booted_stack(
            before_serve=prepare, signer_grants=(f"tenant:{TENANT}",)
        ) as stack:

            def token() -> str:
                return str(held["issuer"].token(AGENT, roles=PERSON_ROLES))

            door = Door(stack, token)
            _wait(
                lambda: _is_a_change(door),
                timeout=120,
                what="the pack of the connector",
                logs=stack["logs"],
            )
            yield {"door": door, "token": token, "url": stack["base_url"]}


def _is_a_change(door: Door) -> bool:
    """Until arbora has the pack, each writing call counts as one that destroys."""
    held = door.post("fleet.call", {**call("add", name="look"), "require_plan": True})
    return bool(held.json()["error"]["details"].get("effect") == "write")


def call(tool: str, **arguments: str) -> dict[str, Any]:
    return {"server": CONNECTOR, "tool": tool, "arguments": arguments}


def ran(host: dict[str, Any]) -> str:
    """Which writing tools have run, one name for each time."""
    answer = host["door"].answer("fleet.call", call("ran"))
    return str(answer["value"]["structuredContent"]["result"])


def command(host: dict[str, Any], *rest: str) -> int:
    known = {"ARBORA_URL": host["url"], "ARBORA_TOKEN": host["token"]()}
    return tools_cli.main(
        ["run", *rest], read=lambda name, other: known.get(name, other)
    )


@pytest.mark.spec("ARBORA-OPS-R867.12")
def test_a_reading_tool_runs_at_once_over_http_and_at_the_command_line(
    host: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    assert "ran:" in ran(host)
    assert command(host, f"{CONNECTOR}/tool/ran", "--json", "{}") == 0
    assert "ran:" in capsys.readouterr().out


@pytest.mark.spec("ARBORA-OPS-R867.12")
def test_a_writing_tool_answers_with_its_plan_and_runs_once_it_comes_back(
    host: dict[str, Any],
) -> None:
    params, key = call("add", name="http"), {"Idempotency-Key": uuid.uuid4().hex}
    held = host["door"].post("fleet.call", params, **key)
    assert held.status_code == 428, held.text
    assert "add-http" not in ran(host)
    details = held.json()["error"]["details"]
    assert details.get("cause") == "uncalibrated", details
    assert details["next_step"]
    plan = {"Arbora-Plan-Ref": details["plan_ref"]}
    host["door"].answer("fleet.call", params, **plan, **key)
    assert ran(host).count("add-http") == 1


@pytest.mark.spec("ARBORA-OPS-R867.12")
def test_an_unmarked_tool_counts_as_writing_and_waits_for_an_approver(
    host: dict[str, Any],
) -> None:
    params, key = call("unmarked", name="http"), {"Idempotency-Key": uuid.uuid4().hex}
    held = host["door"].post("fleet.call", params, **key)
    assert held.status_code == 428, held.text
    details = held.json()["error"]["details"]
    assert details["effect"] == "destructive"
    plan = {"Arbora-Plan-Ref": details["plan_ref"]}
    waits = host["door"].post("fleet.call", params, **plan, **key)
    assert waits.json()["error"]["code"] == "APPROVAL_REQUIRED", waits.text
    assert "unmarked-http" not in ran(host)


@pytest.mark.spec("ARBORA-OPS-R867.12")
def test_the_command_without_a_terminal_names_the_plan_that_confirms_it(
    host: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    run = [f"{CONNECTOR}/tool/add", "--json", json.dumps({"name": "cli"})]
    assert command(host, *run) == 1
    printed = capsys.readouterr().err
    assert "add-cli" not in ran(host)
    found = re.search(r"--plan (arbora_plan:[0-9a-f]{48})", printed)
    assert found is not None, printed
    assert command(host, *run, "--plan", found[1]) == 0
    assert ran(host).count("add-cli") == 1
