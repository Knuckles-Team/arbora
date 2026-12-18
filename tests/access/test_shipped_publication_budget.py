"""Arbora's shipped start-up publications spend no policy budget, whichever rule decides them.

The installed engine exports several schemas that start-up publishes under one action
kind. An operator rule that names the task-plan component only sets its tier; the
rule's inherited rate and blast-radius budgets must not hold the publications that
follow (ARBORA-FLEET-R015.8).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from arbora.access.action_policy import (
    DEFAULT_POLICY,
    TIER_AUTO_NOTIFY,
    ActionPolicy,
    ActionRequest,
)
from arbora.access.shipped_publications import spends_blast_budget
from arbora.api import task_plan_schema as schema
from tests.access.test_builtin_pack_budget import _RecordingLedger

pytestmark = pytest.mark.spec("ARBORA-FLEET-R015.8")


def _publication(component_id: str, digest: str) -> ActionRequest:
    return ActionRequest(
        kind=schema.PURPOSE_ID,
        target=component_id,
        params={"content_digest": digest},
        source="arbora",
        reason="publish",
        actor_id="actor",
    )


def test_the_shipped_components_leave_the_blast_budget_whole() -> None:
    ids = set(schema.shipped_publication_digests())
    assert ids
    for component in ids:
        assert spends_blast_budget(schema.PURPOSE_ID, component) is False
    assert spends_blast_budget(schema.PURPOSE_ID, "operator.authored.schema") is True


def test_an_operator_rule_does_not_make_a_shipped_publication_spend_the_cap(
    tmp_path: Path,
) -> None:
    digests = schema.shipped_publication_digests()
    assert len(digests) > 3, "the cap is only reachable with more than three exports"
    policy = {
        **DEFAULT_POLICY,
        "rules": [
            {
                "kind": schema.PURPOSE_ID,
                "target": schema.COMPONENT_ID,
                "tier": TIER_AUTO_NOTIFY,
            },
            *DEFAULT_POLICY["rules"],
        ],
    }
    path = tmp_path / "policy.json"
    path.write_text(json.dumps(policy))
    ledger = _RecordingLedger()
    decider = ActionPolicy(ledger, policy_path=path)
    for component, digest in digests.items():
        decision = decider.decide(_publication(component, digest))
        assert decision.allowed, (component, decision.reason)
    assert {row["target"] for row in ledger.decisions} == set(digests)
