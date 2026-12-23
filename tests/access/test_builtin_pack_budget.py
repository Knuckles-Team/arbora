"""Built-in content-pack imports leave the connector budget whole (ARBORA-FLEET-R015.7).

A fresh deploy imports Arbora's first-party content packs unattended. Those
imports are pre-authorized provisioning, so they must not spend the
blast-radius target budget that fleet connector onboarding relies on.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from arbora.access.action_policy import (
    DEFAULT_POLICY,
    TIER_AUTO_NOTIFY,
    ActionPolicy,
    ActionPolicyPorts,
    ActionRequest,
)
from arbora.access.shipped_publications import BUILTIN_CONTENT_PACKS, PACK_IMPORT_KIND
from tests._eg_fakes import HeldActions

pytestmark = pytest.mark.spec("ARBORA-FLEET-R015.7")

_CONNECTORS = ("conn-a", "conn-b", "conn-c")


class _RecordingLedger:
    """Keeps every written ``ActionDecision`` row and answers ledger scans."""

    def __init__(self) -> None:
        self.decisions: list[dict[str, Any]] = []
        self.approvals: list[str] = []
        # Held decisions file their approval through the port, never as a node write.
        self.held = HeldActions()

    def query_cypher(self, query: str, params: Any = None) -> list[Any]:
        if "count(d)" in query:
            return [{"n": 0}]
        if "ActionDecision" in query:
            kind = (params or {}).get("kind")
            return [dict(row) for row in self.decisions if row["kind"] == kind]
        return []

    process_cypher = query_cypher

    def create_node(self, node_id: str, label: str, props: dict[str, Any]) -> bool:
        if label == "ActionDecision":
            self.decisions.append(
                {
                    "id": node_id,
                    "kind": props["kind"],
                    "target": props["target"],
                    "decision": props["decision"],
                    "ts": props["decided_unix"],
                }
            )
        elif label == "ActionApproval":
            self.approvals.append(node_id)
        return True


def _policy(tmp_path, ledger: _RecordingLedger, connectors: tuple[str, ...]):
    """The shipped default plus the operator's admission of ``connectors``."""
    policy = {
        **DEFAULT_POLICY,
        "rules": [
            *(
                {"kind": PACK_IMPORT_KIND, "target": name, "tier": TIER_AUTO_NOTIFY}
                for name in connectors
            ),
            *DEFAULT_POLICY["rules"],
        ],
    }
    path = tmp_path / "action_policy.json"
    path.write_text(json.dumps(policy))
    ports = ActionPolicyPorts(approvals=ledger.held)
    return ActionPolicy(ledger, policy_path=path, ports=ports)


def _import(policy: ActionPolicy, target: str):
    return policy.decide(
        ActionRequest(kind=PACK_IMPORT_KIND, target=target, source="arbora")
    )


def test_fresh_deploy_leaves_the_full_budget_for_connectors(tmp_path):
    cap = DEFAULT_POLICY["defaults"]["blast_radius"]["max_targets"]
    assert len(_CONNECTORS) == cap
    ledger = _RecordingLedger()
    policy = _policy(tmp_path, ledger, _CONNECTORS)

    for pack in BUILTIN_CONTENT_PACKS:
        assert _import(policy, pack).allowed, pack
    for connector in _CONNECTORS:
        decision = _import(policy, connector)
        assert decision.allowed, (connector, decision.reason)

    assert ledger.approvals == []
    assert ledger.held.filed == []
    assert {row["target"] for row in ledger.decisions} == {
        *BUILTIN_CONTENT_PACKS,
        *_CONNECTORS,
    }


def test_connector_imports_beyond_the_cap_are_still_held(tmp_path):
    extra = "conn-d"
    ledger = _RecordingLedger()
    policy = _policy(tmp_path, ledger, (*_CONNECTORS, extra))

    for pack in BUILTIN_CONTENT_PACKS:
        assert _import(policy, pack).allowed
    for connector in _CONNECTORS:
        assert _import(policy, connector).allowed

    held = _import(policy, extra)
    assert not held.allowed
    assert "blast-radius cap" in held.reason
    # The hold filed exactly one approval lease for the over-cap import.
    assert len(ledger.held.filed) == 1
