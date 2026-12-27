"""One external server, registered at run time on a fully booted arbora with the live engine.

ARBORA-FLEET-R101.10: a server arbora has never heard of is registered, admitted and
called through the served door, asks for approval on a write tool, is stopped, and
stays stopped across a restart of arbora. No config file changes at any step.
"""

from __future__ import annotations

import asyncio
import json
import os
import tempfile
import uuid
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastmcp import FastMCP

from tests import test_real_boot as real_boot
from tests.fleet.external_support import mcp_app, serve
from tests.identity.test_console_confirm_real_boot import (
    _done,
    _root,
    _sent_with_its_plan,
)
from tests.identity.test_provider_sign_in_real_boot import call
from tests.test_real_boot import (  # noqa: F401
    _booted_stack,
    _mcp_session,
    _structured,
    pytestmark,
)

NAME = "tiny-unknown"


def _boot_root() -> Path:
    """Where the engine store lives: the idle drive when the host names one."""
    root = Path(os.environ.get("ARBORA_BOOT_ROOT", tempfile.gettempdir()))
    root.mkdir(parents=True, exist_ok=True)
    return root


def _tiny_server(calls: list[str]) -> FastMCP:
    server = FastMCP("tiny")

    @server.tool(name="read_note", description="Read the note.")
    def read_note(key: str) -> str:
        calls.append("read_note")
        return f"note:{key}"

    @server.tool(name="write_note", description="Write the note.")
    def write_note(key: str) -> str:
        calls.append("write_note")
        return f"wrote:{key}"

    return server


async def _intent(
    client: Any, tool: str, op: str, params: dict[str, Any], plan_ref: str = ""
) -> dict[str, Any]:
    arguments: dict[str, Any] = {"op": op, "params": params}
    if tool != "ask":
        if not plan_ref:
            # A cold engine holds every write until its plan is confirmed
            # (ARBORA-OPS-R867.2): preview first, then execute under the plan.
            preview = _structured(
                await client.call_tool(tool, {**arguments, "require_plan": True})
            )
            plan_ref = _find_plan_ref(preview)
        arguments.update(execute=True, idempotency_key=f"x-{uuid.uuid4().hex[:10]}")
        if plan_ref:
            # The plan was asked for, so the execute asks for it too: a plan
            # reference on a call no plan gates is refused PLAN_MISMATCH.
            arguments.update(plan_ref=plan_ref, require_plan=True)
    return _structured(await client.call_tool(tool, arguments))


async def _manage(
    stack: dict[str, Any], op_id: str, params: dict[str, Any]
) -> dict[str, Any]:
    """One operation that a person carries out on their page (ARBORA-OPS-R918.27).

    The page posts it itself; the same operation through an intent tool has no client.
    """
    url = f"{stack['base_url']}/api/v1/ops/{op_id}"
    body = {**params, "require_plan": True}
    headers = {"Authorization": f"Bearer {stack['token']}"}
    async with httpx.AsyncClient(timeout=120) as http:
        preview = (await http.post(url, json=body, headers=headers)).json()
        plan_ref = _find_plan_ref(preview)
        if not plan_ref:
            return preview
        headers |= {
            "Arbora-Plan-Ref": plan_ref,
            "Idempotency-Key": f"x-{uuid.uuid4().hex[:10]}",
        }
        return (await http.post(url, json=body, headers=headers)).json()


def _find_plan_ref(value: Any) -> str:
    """The ``plan_ref`` a preview carries, wherever its envelope puts it."""
    if isinstance(value, dict):
        ref = value.get("plan_ref")
        if isinstance(ref, str) and ref:
            return ref
        for item in value.values():
            found = _find_plan_ref(item)
            if found:
                return found
    elif isinstance(value, list):
        for item in value:
            found = _find_plan_ref(item)
            if found:
                return found
    return ""


def _payload(answer: dict[str, Any]) -> Any:
    """The operation's value: the served result unwraps its ``value`` envelope."""
    result = answer["result"]
    return result.get("value", result) if isinstance(result, dict) else result


async def _servers(client: Any) -> dict[str, Any]:
    listed = await _intent(client, "ask", "fleet.servers", {})
    rows = _payload(listed)
    rows = rows.get("servers", rows) if isinstance(rows, dict) else rows
    return {row["name"]: row for row in rows if isinstance(row, dict)}


async def _registry_bound(stack: dict[str, Any]) -> None:
    """Wait until the fleet onboarding has bound the server registry.

    Liveness and readiness report the engine, not the fleet: the registry binds when the
    catalog warm-up hands over to onboarding, and until it does a registration answers
    ``UNAVAILABLE``. Enabling a server that does not exist answers ``UNAVAILABLE`` until
    then and a refusal after it, and changes nothing.
    """
    loop = asyncio.get_running_loop()
    deadline = loop.time() + 300.0
    while True:
        try:
            async with await _mcp_session(stack):
                probe = await _manage(
                    stack, "fleet.server.enable", {"name": "absent-probe"}
                )
            if probe.get("error", {}).get("code") not in (None, "UNAVAILABLE"):
                return
        except Exception:  # not yet serving: asked again until the deadline
            if loop.time() > deadline:
                raise
        if loop.time() > deadline:
            raise AssertionError(f"the server registry never bound\n{stack['logs']()}")
        await asyncio.sleep(2.0)


class _Admin:
    """An administrator, signed in at arbora's page."""

    def __init__(self, provider: Any, person: Any, logs: Any) -> None:
        self.provider, self.person, self.logs = provider, person, logs

    def sent(self, op: str, params: dict[str, Any]) -> dict[str, Any]:
        """One operation, with its plan where arbora asks for one."""
        status, answer = call(self.person, op, params)
        if status == 428:
            sent = _sent_with_its_plan(self.person, op, params)
            answer = sent.json()
        return dict(answer)

    def done(self, op: str, params: dict[str, Any]) -> Any:
        answer = self.sent(op, params)
        assert answer["ok"] is True, f"{op}: {answer}\n{self.logs()}"
        return _payload(answer)

    def server(self) -> dict[str, Any]:
        rows = self.done("fleet.servers", {})["servers"]
        return dict(next((row for row in rows if row["name"] == NAME), {}))

    def read(self, key: str) -> dict[str, Any]:
        wanted = {"server": NAME, "tool": "read_note", "arguments": {"key": key}}
        return self.sent("fleet.call", wanted)


def _registered(admin: _Admin, base: str) -> dict[str, Any]:
    """The registration, once the fleet is ready for it."""
    address = {"url": f"{base}/mcp", "allowed_private_hosts": ["127.0.0.1"]}
    answers: list[dict[str, Any]] = []

    def bound() -> bool:
        answers.append(admin.sent("fleet.server.register", {"name": NAME, **address}))
        return (answers[-1].get("error") or {}).get("code") != "UNAVAILABLE"

    real_boot._wait(bound, timeout=300, what="the server registry", logs=admin.logs)
    assert answers[-1]["ok"] is True, f"{answers[-1]}\n{admin.logs()}"
    return dict(_payload(answers[-1]))


@pytest.mark.spec("ARBORA-FLEET-R101.10", "ARBORA-FLEET-R101.33")
@pytest.mark.timeout(real_boot.HEAVY_BOOT_TEST_TIMEOUT_S)
def test_an_unknown_server_is_registered_approved_used_and_stopped() -> None:
    calls: list[str] = []
    tiny = mcp_app(_tiny_server(calls))
    page = {"AUTH_APPROVAL_CLIENTS": '["web"]'}
    with serve(tiny) as base, _root(**page) as (stack, provider, _browser, person):
        admin = _Admin(provider, person, stack["logs"])
        assert _registered(admin, base)["class"] == "pending"

        # Pending: listed with its reason and its next step, never asked or called.
        row = admin.server()
        assert (row["class"], row["state"]) == ("pending", "pending"), row
        assert row["reachable"] is False and not tiny.requests, row
        assert admin.read("a")["ok"] is False and not calls

        # The person signs in again for the private address; then arbora asks the server.
        step = row["approve_endpoint"]
        _done(provider, person, step["op"], step["params"])
        given = admin.server()["admit"]["params"]
        effects = {"read_note": "read", "write_note": "write"}
        admitted = admin.done("fleet.server.admit", {**given, "effects": effects})
        assert admitted["class"] == "external"

        read = admin.read("a")
        assert read["ok"] is True and "note:a" in json.dumps(read), read
        assert all("authorization" not in r for r in tiny.requests)

        # Each write of an external server asks a person, so nothing ran here.
        write = {"server": NAME, "tool": "write_note", "arguments": {"key": "a"}}
        status, asked = call(person, "fleet.call", write)
        assert status == 428 and calls == ["read_note"], asked
        assert asked["error"]["details"]["effect"] == "destructive", asked

        # Removing is held for an approver. Disabling is the operator's own stop.
        held = admin.sent("fleet.server.remove", {"name": NAME})
        assert held["error"]["code"] == "APPROVAL_REQUIRED", held
        admin.done("fleet.server.disable", {"name": NAME})
        assert admin.server()["state"] == "disabled"

        stack["restart_arbora"]()
        _wait_for_the_page(admin)
        assert admin.server().get("state", "disabled") == "disabled"
        assert admin.read("b")["ok"] is False and calls == ["read_note"]


def _wait_for_the_page(admin: _Admin) -> None:
    def listed() -> bool:
        status, _answer = call(admin.person, "fleet.servers", {})
        return bool(status == 200)

    real_boot._wait(listed, timeout=300, what="the page", logs=admin.logs)
