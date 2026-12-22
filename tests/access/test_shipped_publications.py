"""Arbora's own shipped publications run unattended at their shipped digest (ARBORA-FLEET-R015.8).

Arbora publishes its task-plan schema, its ranking and control-step schemas and its
deployment library at start-up. That is built-in content: the shipped default policy
runs it audited and unattended, but only when the published digest equals the digest
Arbora ships. A publication an operator or agent authored carries another digest and
keeps the approval hold.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from arbora.access.action_policy import (
    DECISION_ALLOW_NOTIFY,
    DEFAULT_POLICY,
    TIER_FORBIDDEN,
    ActionPolicy,
    ActionRequest,
)
from arbora.api import task_plan_schema
from arbora.deployment import assembly_library

pytestmark = pytest.mark.spec("ARBORA-FLEET-R015.8")

_SHIPPED_SCHEMA = {task_plan_schema.COMPONENT_ID: "sha256:" + "a" * 64}


class _Ledger:
    """The minimal engine surface the policy gate audits through."""

    def __init__(self) -> None:
        self.written: list[str] = []

    def create_node(self, node_id: str, label: str, properties: dict) -> bool:
        self.written.append(node_id)
        return True

    def query_cypher(self, query: str, params: dict | None = None) -> list[dict]:
        return [{"n": 0}] if "count(" in query else []

    process_cypher = query_cypher


@pytest.fixture
def shipped_schema(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    """The digests the installed engine exports, fixed at the engine boundary."""
    monkeypatch.setattr(
        task_plan_schema, "shipped_publication_digests", lambda: _SHIPPED_SCHEMA
    )
    return _SHIPPED_SCHEMA


def _gate(policy_path: Path | None = None) -> ActionPolicy:
    return ActionPolicy(engine=_Ledger(), policy_path=policy_path)


def _library(digest: str | None, tenant: str = "tenant-a") -> ActionRequest:
    params = {} if digest is None else {"content_digest": digest}
    return ActionRequest(
        kind=assembly_library.PURPOSE_ID,
        target=f"{assembly_library.TEMPLATE_PREFIX}{tenant}",
        params=params,
    )


def _schema(digest: str | None, target: str | None = None) -> ActionRequest:
    params = {} if digest is None else {"content_digest": digest}
    return ActionRequest(
        kind=task_plan_schema.PURPOSE_ID,
        target=target or task_plan_schema.COMPONENT_ID,
        params=params,
    )


def test_the_deployment_library_at_its_shipped_digest_runs_unattended() -> None:
    decision = _gate().decide(_library(assembly_library.shipped_digest()))

    assert decision.decision == DECISION_ALLOW_NOTIFY
    assert decision.rule_origin == "builtin"
    assert decision.receipt is not None and decision.receipt.authorizes_effect


def test_the_deployment_library_at_any_other_digest_is_held() -> None:
    gate = _gate()
    for digest in ("sha256:" + "0" * 64, None):
        decision = gate.decide(_library(digest))
        assert not decision.allowed
        assert decision.decision != DECISION_ALLOW_NOTIFY


def test_a_task_plan_schema_at_its_shipped_digest_runs_unattended(
    shipped_schema: dict[str, str],
) -> None:
    decision = _gate().decide(_schema(shipped_schema[task_plan_schema.COMPONENT_ID]))

    assert decision.decision == DECISION_ALLOW_NOTIFY
    assert decision.rule_origin == "builtin"


def test_a_schema_at_another_digest_or_target_is_held(
    shipped_schema: dict[str, str],
) -> None:
    gate = _gate()
    shipped = shipped_schema[task_plan_schema.COMPONENT_ID]
    for request in (
        _schema("sha256:" + "b" * 64),  # an authored body at the shipped target
        _schema(shipped, target="operator.authored.schema"),  # shipped digest, other id
        _schema(None),
    ):
        decision = gate.decide(request)
        assert not decision.allowed, request.target
        assert decision.decision != DECISION_ALLOW_NOTIFY


def test_an_operator_rule_overrides_the_built_in_run(
    tmp_path: Path, shipped_schema: dict[str, str]
) -> None:
    policy = {
        **DEFAULT_POLICY,
        "rules": [
            {
                "kind": task_plan_schema.PURPOSE_ID,
                "target": "*",
                "tier": TIER_FORBIDDEN,
            },
            *DEFAULT_POLICY["rules"],
        ],
    }
    path = tmp_path / "policy.json"
    path.write_text(json.dumps(policy))

    decision = _gate(path).decide(
        _schema(shipped_schema[task_plan_schema.COMPONENT_ID])
    )

    assert not decision.allowed


def test_the_library_digest_follows_the_shipped_content() -> None:
    first = assembly_library.shipped_digest()

    assert first == assembly_library.shipped_digest()
    assert first.startswith("sha256:") and len(first) == len("sha256:") + 64
