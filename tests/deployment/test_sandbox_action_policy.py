"""The sandbox renders the one action policy that authorizes its own start-up work."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from arbora.access.action_policy import (
    DECISION_ALLOW_NOTIFY,
    DEFAULT_POLICY,
    PACK_IMPORT_KIND,
    TIER_APPROVAL,
    TIER_AUTO_NOTIFY,
    ActionPolicy,
    ActionRequest,
)
from arbora.api.task_plan_schema import COMPONENT_ID, PURPOSE_ID
from arbora.deployment import sandbox
from arbora.deployment.assembly_library import PURPOSE_ID as LIBRARY_PURPOSE_ID
from arbora.deployment.sandbox_fleet import load_sandbox_profile


class _Ledger:
    """The minimal engine surface the policy gate audits through."""

    def __init__(self) -> None:
        self.written: list[str] = []

    def create_node(self, node_id: str, label: str, properties: dict) -> bool:
        self.written.append(node_id)
        return True

    def query_cypher(self, query: str, params: dict | None = None) -> list[dict]:
        return [{"n": 0}] if "count(" in query else []


@pytest.mark.spec("ARBORA-DEPLOY-R019.11")
def test_the_sandbox_policy_authorizes_its_closed_fleet_and_nothing_else(
    tmp_path: Path,
) -> None:
    profile = load_sandbox_profile()

    # The rendered environment names the one policy file inside the config dir.
    rendered = sandbox.render_sandbox(engine_port=19100, config_dir=tmp_path)
    policy_path = tmp_path / sandbox.ACTION_POLICY_FILENAME
    assert rendered["environment"]["ACTION_POLICY_PATH"] == str(policy_path)

    # The write produces exactly that file, and it parses back to the policy.
    written = sandbox._write_action_policy(tmp_path, profile)
    assert written == policy_path
    policy = json.loads(written.read_text(encoding="utf-8"))

    # Exactly three additions sit in front of every shipped rule, which is kept.
    shipped = list(DEFAULT_POLICY["rules"])
    additions = policy["rules"][: -len(shipped)]
    assert policy["rules"][len(additions) :] == shipped
    assert len(additions) == len(profile.entries) + 2

    fleet_size = len(profile.entries)
    for entry, rule in zip(profile.entries, additions[:fleet_size], strict=True):
        assert rule == {
            "kind": PACK_IMPORT_KIND,
            "target": entry.server,
            "tier": TIER_AUTO_NOTIFY,
            "blast_radius": {"max_targets": fleet_size, "window_s": 3600},
        }
    assert additions[fleet_size] == {
        "kind": PURPOSE_ID,
        "target": COMPONENT_ID,
        "tier": TIER_AUTO_NOTIFY,
    }
    assert additions[fleet_size + 1] == {
        "kind": LIBRARY_PURPOSE_ID,
        "target": "*",
        "tier": TIER_AUTO_NOTIFY,
    }

    # The shipped defaults are kept untouched, tier included.
    assert policy["defaults"] == DEFAULT_POLICY["defaults"]
    assert policy["defaults"]["tier"] == TIER_APPROVAL

    # The gate itself, over the written file: the closed set runs unattended
    # and audited, and everything else keeps the shipped hold.
    ledger = _Ledger()
    gate = ActionPolicy(engine=ledger, policy_path=written)
    for entry in profile.entries:
        decision = gate.decide(
            ActionRequest(kind=PACK_IMPORT_KIND, target=entry.server)
        )
        assert decision.decision == DECISION_ALLOW_NOTIFY
    assert len(ledger.written) == fleet_size  # every allowing decision audits
    assert (
        gate.decide(ActionRequest(kind=PURPOSE_ID, target=COMPONENT_ID)).decision
        == DECISION_ALLOW_NOTIFY
    )
    assert (
        gate.decide(
            ActionRequest(kind=LIBRARY_PURPOSE_ID, target="deployment:local")
        ).decision
        == DECISION_ALLOW_NOTIFY
    )
    held = gate.decide(ActionRequest(kind=PACK_IMPORT_KIND, target="fixture-ghost"))
    assert not held.allowed
    assert held.decision != DECISION_ALLOW_NOTIFY
