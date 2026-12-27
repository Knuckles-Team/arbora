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
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastmcp import FastMCP

from tests import test_real_boot as real_boot
from tests.fleet.external_support import mcp_app, serve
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


@pytest.fixture(scope="module")
def stack() -> Iterator[dict[str, Any]]:
    """A booted stack whose operator holds the fleet control scope."""
    # The boot bound is wall-clock; a loaded build host needs a longer one.
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(real_boot, "BOOT_TIMEOUT_S", 480.0)
        with _booted_stack(
            extra_token_roles=("fleet:control", "mcp:admin"), private_root=_boot_root()
        ) as booted:
            asyncio.run(_registry_bound(booted))
            yield booted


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


async def _address_approved(
    stack: dict[str, Any], row: dict[str, Any]
) -> dict[str, Any]:
    """A person approves the private address in ``row``; the server is first asked then."""
    assert row["reachable"] is False, row
    step = row["approve_endpoint"]
    approved = await _manage(stack, step["op"], step["params"])
    assert approved["ok"] is True, json.dumps(approved)
    return dict(_payload(approved))


@pytest.mark.spec("ARBORA-FLEET-R101.10", "ARBORA-FLEET-R101.33")
async def test_an_unknown_unauthenticated_server_is_registered_used_and_removed_for_good(
    stack: dict[str, Any],
) -> None:
    calls: list[str] = []
    tiny = mcp_app(_tiny_server(calls))
    with serve(tiny) as base:
        async with await _mcp_session(stack) as client:
            registered = await _manage(
                stack,
                "fleet.server.register",
                {
                    "name": NAME,
                    "url": f"{base}/mcp",
                    "allowed_private_hosts": ["127.0.0.1"],
                },
            )
            assert registered["ok"] is True, f"{registered}\n{stack['logs']()}"
            assert _payload(registered)["class"] == "pending"

            # Pending: listed with its reason, never callable.
            row = (await _servers(client))[NAME]
            assert row["class"] == "pending" and row["state"] == "pending", row
            refused = await _intent(
                client,
                "act",
                "fleet.call",
                {"server": NAME, "tool": "read_note", "arguments": {"key": "a"}},
            )
            assert refused["ok"] is False and not calls, refused

            row = await _address_approved(stack, row)
            digest = row["admit"]["params"]["definitions_digest"]
            admitted = await _manage(
                stack,
                "fleet.server.admit",
                {
                    "name": NAME,
                    "definitions_digest": digest,
                    "effects": {"read_note": "read", "write_note": "write"},
                },
            )
            assert admitted["ok"] is True, f"{admitted}\n{stack['logs']()}"
            assert _payload(admitted)["class"] == "external"

            read = await _intent(
                client,
                "act",
                "fleet.call",
                {"server": NAME, "tool": "read_note", "arguments": {"key": "a"}},
            )
            assert read["ok"] is True, f"{read}\n{stack['logs']()}"
            assert "note:a" in json.dumps(read["result"])
            assert all("authorization" not in r for r in tiny.requests)

            # Asked without executing: an unapproved write answers its preview.
            asked = _structured(
                await client.call_tool(
                    "act",
                    {
                        "op": "fleet.call",
                        "params": {
                            "server": NAME,
                            "tool": "write_note",
                            "arguments": {"key": "a"},
                        },
                    },
                )
            )
            assert "wrote:a" not in json.dumps(asked), asked
            assert asked["result"] is None, asked  # a preview, not a run
            meta = json.dumps(asked["meta"])
            # Each write of an external server asks a person, so it counts as destructive.
            assert '"effect": "destructive"' in meta and "plan" in meta, meta
            assert calls == ["read_note"], calls  # the write tool never ran unasked

            # Removing is destructive: it is held for an approver, so nothing is removed
            # here (ARBORA-OPS-R009). Disabling is the operator's own stop.
            held = await _manage(stack, "fleet.server.remove", {"name": NAME})
            assert held["ok"] is False, held
            assert held["error"]["code"] == "APPROVAL_REQUIRED", held
            stopped = await _manage(stack, "fleet.server.disable", {"name": NAME})
            assert stopped["ok"] is True, stopped
            assert (await _servers(client))[NAME]["state"] == "disabled"

        await asyncio.to_thread(stack["restart_arbora"])
        async with await _mcp_session(stack) as client:
            after = await _servers(client)
            assert NAME not in after or after[NAME]["state"] == "disabled", after
            gone = await _intent(
                client,
                "act",
                "fleet.call",
                {"server": NAME, "tool": "read_note", "arguments": {"key": "b"}},
            )
            assert gone["ok"] is False, gone
