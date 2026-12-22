"""The operations that write a governance record, through the served door.

Two signed-in people and a service call a booted arbora over HTTP; arbora works with
exactly the roles that a deployment gives its process. Two operations cannot succeed here:
``approvals.step.admit`` needs a playbook approval authority, which no host binds yet, and
``order.proposal.confirm`` needs an order that the engine admitted. For these the door must
answer the reason of the operation itself, never a refusal of arbora's own identity.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Iterator
from typing import Any

import httpx
import pytest

from tests.access.test_approval_decision_real_engine import (
    AGENT,
    OWNER,
    Runtime,
    _prepare,
)
from tests.test_real_boot import ROLES, TENANT, _booted_stack, pytestmark

__all__ = ["pytestmark"]

PERSON_ROLES = (*ROLES, "operator", "approvals:decide", "approvals:read", "kg:write")
RULE = {
    "action_kind": "files.remove",
    "required_role": "operator",
    "quorum": 1,
    "gate_class": "destructive",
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

    def previewed(self, op_id: str, params: dict[str, Any]) -> dict[str, Any]:
        response = self.post(op_id, {**params, "require_plan": True})
        assert response.status_code == 428, (op_id, response.text)
        return dict(response.json()["error"]["details"])

    def confirm(self, op_id: str, params: dict[str, Any], plan_ref: str) -> Any:
        headers = {"Idempotency-Key": uuid.uuid4().hex, "Arbora-Plan-Ref": plan_ref}
        return self.post(op_id, {**params, "require_plan": True}, **headers)

    def confirmed(self, op_id: str, params: dict[str, Any]) -> Any:
        plan_ref = self.previewed(op_id, params)["plan_ref"]
        response = self.confirm(op_id, params, plan_ref)
        assert response.status_code == 200, (
            f"{op_id} answered {response.status_code}: {response.text}\n"
            f"{self._stack['logs']()}"
        )
        return response.json()["result"]


@pytest.fixture(scope="module")
def doors() -> Iterator[dict[str, Door]]:
    held: dict[str, Any] = {}

    def two_people(value: dict[str, Any]) -> None:
        held["issuer"] = value["issuer"]
        asyncio.run(_prepare(Runtime(value), value["signer_key"]))

    with _booted_stack(
        before_serve=two_people, signer_grants=(f"tenant:{TENANT}",)
    ) as stack:
        issuer = held["issuer"]

        def person(name: str) -> Door:
            return Door(stack, lambda: issuer.token(name, roles=PERSON_ROLES))

        service = (*ROLES, "agent:decision-write")
        yield {
            "ann": person(OWNER),
            "bob": person(AGENT),
            "worker": Door(
                stack,
                lambda: issuer.token("arbora-process", email=False, roles=service),
            ),
        }


@pytest.mark.spec("ARBORA-OPS-R918.16")
def test_a_person_sets_and_removes_an_approval_rule(doors: dict[str, Door]) -> None:
    ann = doors["ann"]
    done = ann.confirmed("approvals.rules.set", RULE)
    assert done["value"]["rule"]["approvalRequiredRole"] == "operator"
    removed = ann.confirmed("approvals.rules.remove", {"action_kind": "files.remove"})
    assert removed["value"]["removed"] == "files.remove"


@pytest.mark.spec("ARBORA-OPS-R918.16")
def test_a_receipt_is_issued_by_the_approver_and_spent_once(
    doors: dict[str, Door],
) -> None:
    ann, bob, worker = doors["ann"], doors["bob"], doors["worker"]
    params = {"action_kind": "files.write"}
    ann.previewed("approvals.rules.remove", params)
    items = bob.answer("approvals.list", {})["items"]
    (item,) = [i for i in items if i["op"] == "approvals.rules.remove"]
    decision = {
        "approval_id": item["approval_id"],
        "decision": "approved",
        "plan_digest": item["plan_digest"],
        "reason": "reviewed",
    }
    bob.confirmed("approvals.decide", decision)
    receipt = {
        "approval_id": item["approval_id"],
        "operation": item["op"],
        "proposal_digest": item["plan_digest"],
    }
    issued = bob.confirmed("approvals.receipt.issue", receipt)["value"]
    spend = {**receipt, "receipt_digest": issued["receipt_digest"]}
    first = worker.post(
        "approvals.receipt.spend", spend, **{"Idempotency-Key": uuid.uuid4().hex}
    )
    assert first.status_code == 200, first.text
    again = worker.post(
        "approvals.receipt.spend", spend, **{"Idempotency-Key": uuid.uuid4().hex}
    )
    assert again.json()["error"]["code"] == "PLAN_CONSUMED", again.text


@pytest.mark.spec("ARBORA-OPS-R918.16")
def test_an_operation_without_its_authority_answers_its_own_reason(
    doors: dict[str, Door],
) -> None:
    key = {"Idempotency-Key": uuid.uuid4().hex}
    run = {"playbook_id": "p1", "run_id": "r1"}
    reported = doors["worker"].post(
        "approvals.step.report", {**run, "healthy": True}, **key
    )
    assert reported.json()["error"]["details"]["reason"] == (
        "the run record is unreadable"
    ), reported.text
    step = {**run, "server": "s", "tool": "t", "target": "x"}
    admitted = doors["worker"].post("approvals.step.admit", step, **key)
    assert admitted.json()["error"]["code"] == "APPROVAL_REQUIRED", admitted.text
    order = {
        "proposal_id": "o1",
        "admission_digest": "b" * 64,
        "approver_set_digest": "c" * 64,
    }
    ann = doors["ann"]
    plan_ref = ann.previewed("order.proposal.confirm", order)["plan_ref"]
    refused = ann.confirm("order.proposal.confirm", order, plan_ref)
    assert refused.json()["error"]["code"] == "ORDER_RECEIPT_NOT_FOUND", refused.text
