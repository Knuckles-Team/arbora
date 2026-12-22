"""ARBORA-FLEET-R041.17.5: the imports of a group are judged together, each on its own."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from arbora.access.action_policy import (
    DENIAL_AUDIT_UNRECORDED,
    DENIAL_LEDGER_UNREADABLE,
    DENIAL_RATE_LIMITED,
    ActionPolicy,
    ActionRequest,
)
from arbora.access.action_policy_group import decide_group
from arbora.api.contracts.provisioning import (
    PackImportDecisions,
    ProvisioningAuthorityError,
)
from tests._eg_fakes import SyncControlLeases

pytestmark = pytest.mark.spec("ARBORA-FLEET-R041.17.5")

_POLICY = """version: 1
defaults: {tier: approval_required}
rules:
  - {kind: connector_pack_import, target: denied, tier: forbidden, priority: 9}
  - {kind: connector_pack_import, target: asks, tier: approval_required, priority: 9}
  - {kind: connector_pack_import, target: '*', tier: auto_notify, rate_limit: RATE}
"""


class _Engine:
    """Counts what a group reads and writes."""

    def __init__(self, unlabeled: int = 0, *, writes: bool = True) -> None:
        self.unlabeled, self.writes = unlabeled, writes
        self.control_leases: Any = SyncControlLeases()
        self.reads: list[str] = []
        self.batches: list[list[tuple[str, dict[str, Any]]]] = []

    def query_cypher(self, query: str, params: Any = None) -> list[Any]:
        self.reads.append(query)
        return [{"n": self.unlabeled}] if "count(d)" in query else []

    def create_nodes(self, _label: str, rows: list[Any]) -> list[bool]:
        if not self.writes:
            raise ConnectionError("the answer was lost")
        self.batches.append(rows)
        return [True] * len(rows)

    def create_node(self, *_args: Any) -> bool:
        return self.writes


def _policy(engine: Any, tmp_path: Path, rate: str = "{}") -> ActionPolicy:
    path = tmp_path / "policy.yml"
    path.write_text(_POLICY.replace("RATE", rate))
    return ActionPolicy(engine, policy_path=path)


def _request(target: str) -> ActionRequest:
    return ActionRequest(kind="connector_pack_import", target=target, source="arbora")


def _receipted(decisions: Any) -> set[str]:
    """The request digests that the decisions hold a receipt for."""
    return {d.receipt.request_digest for d in decisions if d.receipt}


def test_each_connector_has_its_own_verdict_and_row(tmp_path: Path) -> None:
    engine = _Engine()
    names = ["a", "denied", "b", "c"]
    decisions = decide_group(_policy(engine, tmp_path), [_request(n) for n in names])
    assert [d.request.target for d in decisions if not d.allowed] == ["denied"]
    (rows,) = engine.batches
    assert [row["target"] for _, row in rows] == names
    assert len({d.audit_id for d in decisions}) == 4
    assert _receipted(decisions) >= {_request(n).digest() for n in ("a", "b", "c")}
    assert sum("governance_rule" in query for query in engine.reads) == 1


def test_a_limit_counts_the_verdicts_of_the_same_group(tmp_path: Path) -> None:
    engine = _Engine()
    policy = _policy(engine, tmp_path, "{max: 1, window_s: 3600}")
    # The limit is for each target: the second request for ``a`` is over it.
    first, second, other = decide_group(
        policy, [_request("a"), _request("a"), _request("b")]
    )
    assert first.allowed and other.allowed
    assert second.denial == DENIAL_RATE_LIMITED


def test_unreadable_evidence_refuses_the_group(tmp_path: Path) -> None:
    limited = "{max: 6, window_s: 3600}"
    unreadable = decide_group(
        _policy(_Engine(unlabeled=3), tmp_path, limited),
        [_request("a"), _request("b")],
    )
    assert {d.denial for d in unreadable} == {DENIAL_LEDGER_UNREADABLE}
    no_approvals = _Engine()
    no_approvals.control_leases = None
    unapproved = decide_group(
        _policy(no_approvals, tmp_path), [_request("a"), _request("b")]
    )
    assert not any(d.allowed for d in unapproved)
    unrecorded = decide_group(
        _policy(_Engine(writes=False), tmp_path), [_request("a"), _request("b")]
    )
    assert {d.denial for d in unrecorded} == {DENIAL_AUDIT_UNRECORDED}


def test_a_verdict_serves_one_connector_once(tmp_path: Path) -> None:
    decisions = decide_group(
        _policy(_Engine(), tmp_path), [_request("b"), _request("denied")]
    )
    verdicts = PackImportDecisions(list(reversed(decisions)))
    assert verdicts.take(_request("b")).allowed
    assert not verdicts.take(_request("denied")).allowed
    for target in ("b", "a"):  # used already, and never judged
        with pytest.raises(ProvisioningAuthorityError):
            verdicts.take(_request(target))
