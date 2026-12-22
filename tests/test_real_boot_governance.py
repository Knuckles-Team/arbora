"""A served arbora refuses each change of an approval rule, and the rule stays as it was.

Two signed-in people and a service call a booted arbora over HTTP; arbora works with
exactly the roles that a deployment gives its process. The operations that write a
governance record on the caller's tenant stay refused until their own check of the
approval is complete.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import Iterator
from typing import Any

import httpx
import msgpack
import pytest

from tests.access.test_approval_decision_real_engine import (
    AGENT,
    OWNER,
    Runtime,
    _prepare,
)
from tests.test_real_boot import (
    PROCESS_SUBJECT,
    ROLES,
    TENANT,
    TENANT_GRAPH,
    _booted_stack,
    pytestmark,
)

__all__ = ["pytestmark"]

PERSON_ROLES = (*ROLES, "operator", "approvals:decide", "approvals:read", "kg:write")
RULE: dict[str, Any] = {
    "action_kind": "approvals.rules.remove",
    "required_role": "operator",
    "quorum": 1,
    "gate_class": "production_qa",
    "expiry_ms": 60_000,
}


class Door:
    """One signed-in caller at the HTTP door."""

    def __init__(self, stack: dict[str, Any], token: Any) -> None:
        self._stack, self._token = stack, token

    def post(self, op_id: str, params: dict[str, Any], **headers: str) -> Any:
        return httpx.post(
            f"{self._stack['base_url']}/api/v1/ops/{op_id}",
            json=params,
            headers={"Authorization": f"Bearer {self._token()}", **headers},
            timeout=120,
        )

    def answer(self, op_id: str, params: dict[str, Any], **headers: str) -> Any:
        response = self.post(op_id, params, **headers)
        assert response.status_code == 200, (
            f"{op_id} answered {response.status_code}: {response.text}\n"
            f"{self._stack['logs']()}"
        )
        return response.json()["result"]


@pytest.fixture(scope="module")
def doors() -> Iterator[dict[str, Any]]:
    held: dict[str, Any] = {}

    def two_people(value: dict[str, Any]) -> None:
        held["issuer"], held["runtime"] = value["issuer"], Runtime(value)
        asyncio.run(_prepare(held["runtime"], value["signer_key"]))

    with _booted_stack(
        before_serve=two_people, signer_grants=(f"tenant:{TENANT}",)
    ) as stack:
        issuer = held["issuer"]

        def person(name: str) -> Door:
            return Door(stack, lambda: issuer.token(name, roles=PERSON_ROLES))

        def assistant() -> str:
            # An agent under the login of an operator, over a client of its own.
            return str(issuer.token(OWNER, roles=PERSON_ROLES, client="assistant"))

        service = (*ROLES, "agent:decision-write")
        yield {
            "runtime": held["runtime"],
            "ann": person(OWNER),
            "bob": person(AGENT),
            "agent": Door(stack, assistant),
            "worker": Door(
                stack,
                lambda: issuer.token("arbora-process", email=False, roles=service),
            ),
        }


REFUSED: dict[str, tuple[str, dict[str, Any]]] = {
    "approvals.rules.set": ("ann", RULE),
    "approvals.rules.remove": ("ann", {"action_kind": RULE["action_kind"]}),
    "approvals.receipt.issue": (
        "ann",
        {"approval_id": "a1", "operation": "o1", "proposal_digest": "b" * 64},
    ),
    "approvals.step.report": (
        "worker",
        {"playbook_id": "p1", "run_id": "r1", "healthy": True},
    ),
}


def rule_of(runtime: Runtime, kind: str) -> dict[str, Any]:
    """The rule that the engine applies to one operation, asked of the engine itself."""
    from medulla.generated import send_by_id

    async def ask() -> Any:
        async with runtime.as_principal(PROCESS_SUBJECT, "kg:read") as client:
            question = {"request": {"operation": kind}}
            return await send_by_id(
                client, "ApprovalGateResolve", question, TENANT_GRAPH
            )

    return dict(asyncio.run(ask()))


@pytest.mark.parametrize("op_id", sorted(REFUSED))
@pytest.mark.spec("ARBORA-OPS-R918.16")
def test_a_served_arbora_refuses_the_operation_and_changes_no_rule(
    doors: dict[str, Any], op_id: str
) -> None:
    who, params = REFUSED[op_id]
    before = rule_of(doors["runtime"], RULE["action_kind"])
    assert before["gate"] not in (None, "unresolved"), before
    for plan in ({}, {"require_plan": True}):
        key = {"Idempotency-Key": uuid.uuid4().hex}
        refused = doors[who].post(op_id, {**params, **plan}, **key)
        assert refused.json()["error"]["code"] == "SUBJECT_ACCESS_DENIED", refused.text
    assert rule_of(doors["runtime"], RULE["action_kind"]) == before


async def _write_damaged_rule(runtime: Runtime, rule_id: str) -> None:
    from medulla.generated import send_by_id

    label = {"type": "governance_rule", "node_type": "governance_rule"}
    place = {"scope": "action_policy", "kind": "restart", "target": "host-1"}
    body = msgpack.packb({**label, **place, "tier": "forbiden"})
    params = {"node_id": rule_id, "properties_msgpack": body}
    async with runtime.as_principal(PROCESS_SUBJECT, "kg:write", "node:write") as held:
        await send_by_id(held, "AddNode", params, TENANT_GRAPH)


def _stored_rules(door: Door) -> dict[str, dict[str, Any]]:
    found = door.answer("policy.action_rules.list", {"after": ""})
    return {rule["rule_id"]: rule for rule in found["rules"]}


@pytest.mark.spec("ARBORA-OPS-R918.34")
def test_an_operator_lists_and_removes_a_stored_action_rule(
    doors: dict[str, Any],
) -> None:
    """Asked for on the page by one operator, approved there by another, removed once."""
    asyncio.run(_write_damaged_rule(doors["runtime"], "rule:served"))
    rule = _stored_rules(doors["ann"])["rule:served"]
    assert rule["state"] == "damaged"

    params = {"rule_id": "rule:served", "effect": rule["effect"], "require_plan": True}

    def ask(**plan: str) -> dict[str, Any]:
        key = {"Idempotency-Key": uuid.uuid4().hex}
        response = doors["ann"].post(
            "policy.action_rules.remove", params, **plan, **key
        )
        return dict(response.json())

    plan = {"Arbora-Plan-Ref": ask()["error"]["details"]["plan_ref"]}
    waiting = ask(**plan)["error"]
    assert waiting["code"] == "APPROVAL_REQUIRED", waiting
    wanted = {"approval_id": waiting["details"]["approval_id"]}
    item = doors["bob"].answer("approvals.get", wanted)["item"]
    assert json.loads(item["request"]["arguments"])["effect"] == rule["effect"]
    decision = {"decision": "approved", "reason": "read"}
    decision["plan_digest"] = item["plan_digest"]
    key = {"Idempotency-Key": uuid.uuid4().hex}
    doors["bob"].answer("approvals.decide", {**wanted, **decision}, **key)

    assert ask(**plan)["result"]["removed"] == "rule:served"
    assert "rule:served" not in _stored_rules(doors["bob"])


@pytest.mark.parametrize("other", ["agent", "worker"])
@pytest.mark.spec("ARBORA-OPS-R918.34")
def test_no_agent_removes_a_stored_action_rule(
    doors: dict[str, Any], other: str
) -> None:
    """Also under the login of an operator: the removal is a person's own act."""
    asyncio.run(_write_damaged_rule(doors["runtime"], f"rule:{other}"))
    rule = _stored_rules(doors["bob"])[f"rule:{other}"]
    params = {"rule_id": rule["rule_id"], "effect": rule["effect"]}
    key = {"Idempotency-Key": uuid.uuid4().hex}
    refused = doors[other].post("policy.action_rules.remove", params, **key)
    assert refused.status_code == 403, refused.text
    assert rule["rule_id"] in _stored_rules(doors["bob"])
