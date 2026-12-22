"""An approval rule changes through the served door, with two signed-in people.

arbora works with exactly the roles that a deployment gives its process. The other
operations that write a governance record on the caller's tenant stay refused: their own
check of the approval comes first.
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

    def previewed(self, op_id: str, params: dict[str, Any]) -> dict[str, Any]:
        response = self.post(op_id, {**params, "require_plan": True})
        assert response.status_code == 428, (op_id, response.text)
        return dict(response.json()["error"]["details"])

    def waiting(self, op_id: str) -> dict[str, dict[str, Any]]:
        """The approvals of one operation that this person can decide, by identifier."""
        items = self.answer("approvals.list", {})["items"]
        return {i["approval_id"]: i for i in items if i["op"] == op_id}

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


def approved(asker: Door, approver: Door, op_id: str, params: dict[str, Any]) -> Any:
    """Preview as one person, approve as another: the plan and its approval."""
    before = approver.waiting(op_id)
    plan_ref = asker.previewed(op_id, params)["plan_ref"]
    waiting = approver.waiting(op_id)
    (item,) = [waiting[key] for key in waiting.keys() - before.keys()]
    decision = {
        "approval_id": item["approval_id"],
        "decision": "approved",
        "plan_digest": item["plan_digest"],
        "reason": "reviewed",
    }
    approver.confirmed("approvals.decide", decision)
    return plan_ref, item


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
    ann, bob = doors["ann"], doors["bob"]
    done = ann.confirmed("approvals.rules.set", RULE)
    assert done["value"]["rule"]["approvalRequiredRole"] == "operator"
    params = {"action_kind": "files.remove"}
    plan_ref, _item = approved(ann, bob, "approvals.rules.remove", params)
    removed = ann.confirm("approvals.rules.remove", params, plan_ref)
    assert removed.status_code == 200, removed.text
    assert removed.json()["result"]["value"]["removed"] == "files.remove"


CLOSED: dict[str, tuple[str, dict[str, Any]]] = {
    "approvals.receipt.issue": (
        "ann",
        {"approval_id": "a1", "operation": "o1", "proposal_digest": "b" * 64},
    ),
    "approvals.step.report": (
        "worker",
        {"playbook_id": "p1", "run_id": "r1", "healthy": True},
    ),
}


@pytest.mark.parametrize("op_id", sorted(CLOSED))
@pytest.mark.spec("ARBORA-OPS-R918.16")
def test_an_operation_whose_own_check_is_open_stays_refused(
    doors: dict[str, Door], op_id: str
) -> None:
    who, params = CLOSED[op_id]
    key = {"Idempotency-Key": uuid.uuid4().hex}
    refused = doors[who].post(op_id, params, **key)
    assert refused.json()["error"]["code"] == "SUBJECT_ACCESS_DENIED", refused.text
