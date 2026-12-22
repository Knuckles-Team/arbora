"""One person approves one call of a connector tool that does not say what it does.

A served arbora on a fresh store: nobody has written an approval rule, and nobody can in
this version. The call still gets a request that an operator decides, for exactly this
server, tool and arguments, and the decision counts once.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from medulla import MedullaClient

from arbora.api.domain.mcp_server.effect_journal import EFFECT_KIND
from arbora.semantic_provisioning import CONTROL_GRAPH
from tests import test_real_boot
from tests._boot_undeclared_connector import ANSWER
from tests.access.test_approval_decision_real_engine import (
    AGENT,
    OWNER,
    Runtime,
    _prepare,
    enter_people,
)
from tests.test_real_boot import (
    CONNECTOR,
    FIXTURES,
    PROCESS_SUBJECT,
    ROLES,
    TENANT,
    _booted_stack,
    pytestmark,
)
from tests.test_real_boot_governance import PERSON_ROLES, Door

__all__ = ["pytestmark"]

UNDECLARED = ("_boot_undeclared_connector.py", *FIXTURES[0][1:])


@pytest.fixture(scope="module")
def people() -> Iterator[dict[str, Any]]:
    held: dict[str, Any] = {}

    def two_people(value: dict[str, Any]) -> None:
        held["issuer"] = value["issuer"]
        asyncio.run(_prepare(Runtime(value), value["signer_key"]))
        asyncio.run(enter_people(Runtime(value), OWNER, AGENT))

    with pytest.MonkeyPatch.context() as patched:
        patched.setattr(test_real_boot, "FIXTURES", (UNDECLARED, *FIXTURES[1:]))
        with _booted_stack(
            before_serve=two_people, signer_grants=(f"tenant:{TENANT}",)
        ) as stack:
            issuer = held["issuer"]

            def person(name: str) -> Door:
                return Door(stack, lambda: issuer.token(name, roles=PERSON_ROLES))

            yield {
                "asks": person(AGENT),
                "decides": person(OWNER),
                "stack": stack,
            }


def call(name: str, tool: str = "erase") -> dict[str, Any]:
    params = {"server": CONNECTOR, "tool": tool, "arguments": {"name": name}}
    return {**params, "require_plan": True}


def once() -> dict[str, str]:
    return {"Idempotency-Key": uuid.uuid4().hex}


def refusal(response: Any) -> dict[str, Any]:
    assert response.status_code != 200, response.text
    return dict(response.json()["error"])


def runs(door: Door) -> str:
    params = {"server": CONNECTOR, "tool": "runs", "arguments": {}}
    return str(door.answer("fleet.call", params, **once()))


def approved(people: dict[str, Any], arguments: dict[str, Any]) -> dict[str, str]:
    """The plan of ``arguments``, after the other person has read and approved it."""
    asks, decides = people["asks"], people["decides"]
    preview = refusal(asks.post("fleet.call", arguments))
    plan = {"Arbora-Plan-Ref": preview["details"]["plan_ref"]}
    for _ in range(2):  # asking again before the decision keeps the request open
        waiting = refusal(asks.post("fleet.call", arguments, **plan, **once()))
        assert waiting["code"] == "APPROVAL_REQUIRED", waiting
        assert "approval_id" in waiting["details"], waiting

    wanted = {"approval_id": waiting["details"]["approval_id"]}
    item = decides.answer("approvals.get", wanted)["item"]
    tool = arguments["tool"]
    assert item["action_class"] == f"fleet.call:{CONNECTOR}:{tool}", item
    read = json.loads(item["request"]["arguments"])
    assert (read["tool"], read["arguments.name"]) == (tool, "[NOT_SHOWN]"), read
    decision = {"decision": "approved", "reason": "checked"}
    decision["plan_digest"] = item["plan_digest"]
    decided = decides.answer("approvals.decide", {**wanted, **decision}, **once())
    assert decided["item"]["state"] == "approved", decided
    return plan


async def _effects(stack: dict[str, Any]) -> list[dict[str, Any]]:
    """Every work item of the graph in which the process keeps the calls it made."""
    found: list[dict[str, Any]] = []
    async with await MedullaClient.connect(
        socket_path=stack["socket_path"],
        auth_secret=stack["secret"],
        graph_name=CONTROL_GRAPH,
        verified_context=Runtime.claims(PROCESS_SUBJECT, ROLES),
    ) as client:
        cursor = None
        while True:
            page = await client.work_items.list(tenant=TENANT, cursor=cursor)
            found += page["items"]
            cursor = page.get("next_cursor")
            if not cursor:
                return found


def kept(stack: dict[str, Any]) -> tuple[set[str], str]:
    """How the recorded calls ended, and the text of every work item."""
    items = asyncio.run(_effects(stack))
    ends = {str(i["status"]) for i in items if i["kind"] == EFFECT_KIND}
    return ends, json.dumps(items, default=str)


@pytest.mark.spec("ARBORA-OPS-R070.1")
def test_a_person_approves_one_call_and_it_runs_once(people: dict[str, Any]) -> None:
    asks, decides = people["asks"], people["decides"]
    other = approved(people, call("c"))
    changed = refusal(asks.post("fleet.call", call("b"), **other, **once()))
    assert changed["code"] == "PLAN_MISMATCH", changed

    plan = approved(people, call("a"))
    assert "runs:0" in runs(asks)
    first = str(asks.answer("fleet.call", call("a"), **plan, **once()))
    assert "erased:a:1" in first, first
    stranger = refusal(decides.post("fleet.call", call("a"), **plan, **once()))
    assert ANSWER not in f"{stranger}{changed}"

    again = asks.answer("fleet.call", call("a"), **plan, **once())
    note = "This call already ran. Its result is not kept."
    assert again == {"already_done": True, "note": note}
    assert "runs:1" in runs(asks)


@pytest.mark.spec("ARBORA-OPS-R070.1")
def test_no_work_item_holds_what_a_connector_answered(people: dict[str, Any]) -> None:
    asks = people["asks"]
    look = {"server": CONNECTOR, "tool": "look"}
    answer = asks.answer(
        "fleet.call", {**look, "arguments": {"broken": False}}, **once()
    )
    assert ANSWER in str(answer), answer
    refusal(asks.post("fleet.call", {**look, "arguments": {"broken": True}}, **once()))

    ends, text = kept(people["stack"])
    assert {"succeeded", "failed"} <= ends, ends
    assert ANSWER not in text

    broken = call("a", "wreck")
    refusal(asks.post("fleet.call", broken, **approved(people, broken), **once()))
    assert ANSWER not in kept(people["stack"])[1]
