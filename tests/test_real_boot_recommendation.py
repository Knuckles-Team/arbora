"""One person asks for a decision, another approves it, and the first carries it out.

The policy of the question demands an approval. A served arbora, its engine and the
sign-in are real; both people act with their own rights and never through a service.
"""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from medulla import decision_client as dc
from medulla import decision_stat as ds
from medulla.decision import policy_digest

from tests.access.test_approval_decision_real_engine import (
    AGENT,
    COLLEAGUE,
    OWNER,
    Runtime,
    _prepare,
    enter_people,
)
from tests.test_real_boot import (
    PROCESS_SUBJECT,
    TENANT,
    TENANT_GRAPH,
    _booted_stack,
    pytestmark,
)
from tests.test_real_boot_governance import Door

__all__ = ["pytestmark"]

DIGEST = "sha256:" + "1" * 64
ASKS = ("query:decide", "kg:read", "registry:read")
APPROVES = ("approvals:decide", "approvals:read", "kg:read", "registry:read")
COMMITS = "agent:decision-write"
RIGHTS = sorted({*COLLEAGUE, *ASKS, COMMITS})


def _publication(name: str, kind: str, **changes: Any) -> dict[str, Any]:
    """The request that puts one component into the library of the tenant."""
    context = {
        "request_id": 1,
        "principal": "principal:sha256:" + "a" * 64,
        "caller_principal": "principal:sha256:" + "a" * 64,
        "attempt_nonce": "01" * 32,
        "tenant_id": TENANT,
        "actor_scope": "action-scope:recommendation",
        "purpose_id": "agent-component:publish",
        "policy_revision": "policy:test",
        "policy_digest": DIGEST,
        "policy_decision_id": "recommendation:test",
        "idempotency_key": name,
        "expected_revision": 0,
        "trace_id": None,
        "created_at_ms": 1,
    }
    component = {
        "component_id": name,
        "kind": kind,
        "version": "1.0.0",
        "content_digest": DIGEST,
        "content_ref": None,
        "facts": {"facts": "opaque"},
        "provenance": {"origin": "native"},
        "summary": name,
        "classification": [],
        "requires": [],
        "declared_capabilities": [],
        "required_capabilities": [],
        "declared_required_capabilities": [],
        "attributes": {},
        "tenant_id": TENANT,
        "actor_scope": context["actor_scope"],
        "purpose_id": context["purpose_id"],
        "policy_digest": DIGEST,
        "source_revision": "fixture-v1",
        "source_revision_digest": DIGEST,
        **changes,
    }
    request = {
        "context": context,
        "component": component,
        "evaluation_receipt_digest": None,
    }
    return {"op": {"op": "publish", "request": request}}


def _schema() -> dict[str, Any]:
    body = ds.feature_schema_body(
        [ds.feature("text", ds.text_bm25("summary", "query"))]
    )
    return _publication(
        "schema", "feature_schema", **ds.body_attributes_for_publish(body)
    )


def _policy() -> dict[str, Any]:
    body = {
        "schema_version": 1,
        "objective": {
            "order": "lexicographic",
            "levels": [
                "uncovered",
                "components",
                "declared_cost",
                "declared_p95_latency",
            ],
        },
        "unknown_cost": "exclude_when_strict",
        "accepted_gap": "0",
        "node_budget": 100_000,
        "max_templates": 8,
        "max_slots": 6,
        "max_nogood_rounds": 8,
        "max_why_not_per_slot": 3,
        "a2a_requires_observation": True,
        "cold_start": {"mode": "advisory_uncalibrated"},
        "statistical": None,
        "approval_required": True,
    }
    return _publication(
        "policy",
        "decision_policy",
        content_digest=policy_digest(body),
        content_ref="git:policies/tools.md@" + "a" * 40,
        attributes={"decision.policy": json.dumps(body)},
    )


async def _publish(runtime: Runtime) -> dict[str, dict[str, Any]]:
    from medulla.generated import send_by_id

    pinned = {}
    async with runtime.as_principal(
        PROCESS_SUBJECT, "agent:library-write", "agent:library-read", "kg:admin"
    ) as held:
        for asked in (_schema(), _policy()):
            answer = await send_by_id(held, "AgentComponent", asked, TENANT_GRAPH)
            entry = answer["component"]
            component = asked["op"]["request"]["component"]
            pinned[component["component_id"]] = {
                "component_id": component["component_id"],
                "kind": component["kind"],
                "definition_digest": entry["definition_digest"],
            }
    return pinned


@pytest.fixture(scope="module")
def doors() -> Iterator[dict[str, Any]]:
    held: dict[str, Any] = {}

    def before(value: dict[str, Any]) -> None:
        held["issuer"], runtime = value["issuer"], Runtime(value)
        asyncio.run(_prepare(runtime, value["signer_key"]))
        asyncio.run(enter_people(runtime, OWNER, AGENT, rights=RIGHTS))
        held["pinned"] = asyncio.run(_publish(runtime))

    with _booted_stack(
        before_serve=before, signer_grants=(f"tenant:{TENANT}",)
    ) as stack:
        issuer = held["issuer"]

        def door(name: str, *roles: str) -> Door:
            return Door(stack, lambda: issuer.token(name, roles=roles))

        yield {
            "pinned": held["pinned"],
            "asks": door(OWNER, *ASKS),
            "asks_with_right": door(OWNER, *ASKS, COMMITS),
            "approves": door(AGENT, *APPROVES),
            "own_word": door(OWNER, *ASKS, *APPROVES, COMMITS),
        }


def _asked(pinned: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """May this agent use a key that its owner bound to the purpose? The engine decides."""
    owner, scopes = "usr:person-0", ["read"]
    usage = {
        "owner": owner,
        "agent_id": "helper",
        "connector": "mail",
        "provider": "example",
        "purpose": "send",
        "scopes": scopes,
    }
    binding = {
        "owner": owner,
        "agents": ["helper"],
        "connectors": ["mail"],
        "providers": ["example"],
        "scopes": scopes,
        "purposes": ["send"],
        "expires_at_ms": int(time.time() * 1000) + 3_600_000,
        "revoked": False,
        "revision": 1,
    }
    return dc.credential_reuse_request(
        TENANT,
        f"reuse.{uuid.uuid4().hex}",
        usage,
        pinned["schema"],
        binding=binding,
        policy={"policy": "pinned", "component": pinned["policy"]},
    )


def _once() -> dict[str, str]:
    return {"Idempotency-Key": uuid.uuid4().hex}


def _sent(door: Door, op_id: str, params: dict[str, Any]) -> httpx.Response:
    """A change with the plan it asks for."""
    key = _once()
    answer = door.post(op_id, params, **key)
    if answer.status_code == 428:
        plan = answer.json()["error"]["details"]["plan_ref"]
        answer = door.post(op_id, params, **key, **{"Arbora-Plan-Ref": plan})
    return answer


def _recommended(doors: dict[str, Any], who: str = "asks") -> dict[str, Any]:
    """The sealed record of a decision that ``who`` asked for."""
    answer = doors[who].post("eg.query.Decide", {"request": _asked(doors["pinned"])})
    assert answer.status_code == 200, answer.text
    [record] = answer.json()["result"]["records"]
    return dict(record)


def _approved(door: Door, record: dict[str, Any]) -> str:
    """The reference of the approval of exactly this record."""
    named = {key: record[key] for key in ("record_id", "record_digest")}
    answer = _sent(door, "decide.recommendation.approve", named)
    assert answer.status_code == 200, answer.text
    return str(answer.json()["result"]["value"]["approval"]["approval_ref"])


def _committed(
    door: Door, record: dict[str, Any], approval: str | None = None
) -> tuple[int, Any]:
    request = {"record": record, "approval": approval}
    answer = _sent(door, "decide.commit", {"request": request})
    said = answer.json()
    return answer.status_code, said.get("result") or said["error"]["code"]


@pytest.mark.spec("ARBORA-OPS-R021.1")
@pytest.mark.spec("ARBORA-OPS-R862")
@pytest.mark.spec("ARBORA-OPS-R863")
def test_an_approved_recommendation_is_carried_out_by_who_asked_for_it(
    doors: dict[str, Any],
) -> None:
    record = _recommended(doors)
    assert record["outcome"]["outcome"] != "abstained", record["outcome"]
    asker = doors["asks_with_right"]
    assert _committed(asker, record) == (403, "APPROVAL_MISSING")

    approval = _approved(doors["approves"], record)
    status, answer = _committed(asker, record, approval)
    assert (status, answer["value"]["replayed"]) == (200, False), answer
    assert answer["value"]["record_id"] == record["record_id"]
    status, again = _committed(asker, record, approval)
    assert (status, again["value"]["replayed"]) == (200, True), again


@pytest.mark.spec("ARBORA-OPS-R021.1")
def test_an_approval_counts_for_one_record_and_never_for_an_own_one(
    doors: dict[str, Any],
) -> None:
    record, other = _recommended(doors), _recommended(doors)
    assert record["record_id"] != other["record_id"]
    asker = doors["asks_with_right"]
    foreign = _approved(doors["approves"], other)
    refused, code = _committed(asker, record, foreign)
    assert (refused, code) == (409, "APPROVAL_DIGEST_MISMATCH")
    own = _approved(doors["own_word"], record)
    assert _committed(asker, record, own) == (403, "ACCESS_DENIED")


@pytest.mark.spec("ARBORA-OPS-R021.1")
def test_a_commit_needs_its_right(doors: dict[str, Any]) -> None:
    record = _recommended(doors)
    approval = _approved(doors["approves"], record)
    for who in ("asks", "approves"):
        assert _committed(doors[who], record, approval) == (403, "SCOPE_REQUIRED"), who
