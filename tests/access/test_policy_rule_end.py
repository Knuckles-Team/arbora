"""A policy rule with an end stops by itself, and the default decides again."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest

from arbora.access import action_policy as ap

pytestmark = pytest.mark.spec("ARBORA-IDENTITY-R019.10")

NOW = 1_790_000_000.0
IMPORT = "connector_pack_import"


def _at(seconds: float) -> str:
    return datetime.fromtimestamp(seconds, UTC).isoformat()


def _window(until: Any, cap: int = 20) -> dict[str, Any]:
    """The rules of a rollout: a wide rule with an end before the permanent one."""
    rule = {"kind": IMPORT, "target": "agent-*", "tier": "auto_notify"}
    wide = {"blast_radius": {"max_targets": cap, "window_s": 3600}, "until": until}
    return {"rules": [{**rule, **wide}, rule]}


def _policy(monkeypatch: pytest.MonkeyPatch, document: dict[str, Any]) -> Any:
    """A policy over ``document`` that remembers what it allowed, like the ledger."""
    policy = ap.ActionPolicy(engine=object())
    ledger: list[dict[str, Any]] = []
    monkeypatch.setattr(
        policy, "_rule_inputs", lambda _source: (_defaults(document), [])
    )
    monkeypatch.setattr(policy, "_recent_decisions", lambda _kind: ledger)
    return policy, ledger


def _defaults(document: dict[str, Any]) -> dict[str, Any]:
    cap = {"max_targets": 3, "window_s": 3600}
    return {"defaults": {"tier": "approval_required", "blast_radius": cap}, **document}


def _allowed(policy: Any, ledger: list[dict[str, Any]], count: int) -> int:
    """How many of ``count`` different connectors the policy lets through."""
    allowed = 0
    for number in range(count):
        request = ap.ActionRequest(kind=IMPORT, target=f"agent-{number}", source="test")
        rule, defaults = policy._match(request)
        blast = rule.blast_radius or defaults["blast_radius"]
        if rule.tier != ap.TIER_AUTO_NOTIFY or policy._blast_exceeded(request, blast):
            continue
        row = {"target": request.target, "decision": ap.DECISION_ALLOW, "ts": ap._now()}
        ledger.append(row)
        allowed += 1
    return allowed


def test_a_rule_with_an_end_stops_by_itself(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ap, "_now", lambda: NOW)
    policy, ledger = _policy(monkeypatch, _window(_at(NOW + 60)))
    assert _allowed(policy, ledger, 25) == 20  # the group ends, the rest is held

    monkeypatch.setattr(ap, "_now", lambda: NOW + 60)  # the end itself is outside
    ledger.clear()
    assert _allowed(policy, ledger, 25) == 3  # the default cap decides again


@pytest.mark.parametrize("until", ["tomorrow", "2026-12-22T10:00:00", 1790000000, ""])
@pytest.mark.parametrize(
    ("tier", "kept"),
    [("auto_notify", ap.TIER_APPROVAL), ("forbidden", ap.TIER_FORBIDDEN)],
)
def test_an_end_that_cannot_be_read_widens_nothing(
    until: Any, tier: str, kept: str
) -> None:
    raw = {"kind": IMPORT, "tier": tier, "until": until}
    rule = ap._coerce_rule(raw, origin="file")
    assert rule is not None
    assert (rule.tier, rule.until) == (kept, None)


@pytest.mark.parametrize("until", [None, "tomorrow"])
@pytest.mark.parametrize("cap", [20, 0])
def test_a_wider_cap_without_an_end_does_not_apply(
    monkeypatch: pytest.MonkeyPatch, until: Any, cap: int
) -> None:
    document = _window(until, cap)
    policy, ledger = _policy(monkeypatch, document)
    assert _allowed(policy, ledger, 25) == 3  # the permanent rule, with the default cap

    del document["rules"][1]
    policy, ledger = _policy(monkeypatch, document)
    assert _allowed(policy, ledger, 25) == 0  # no other rule: each import asks


def test_a_narrower_cap_needs_no_end(monkeypatch: pytest.MonkeyPatch) -> None:
    policy, ledger = _policy(monkeypatch, _window(None, 2))
    assert _allowed(policy, ledger, 25) == 2


def test_a_configured_policy_with_an_unreadable_end_is_refused(tmp_path: Any) -> None:
    from tests.access.test_action_policy_source import _policy as configured

    raw = {"kind": IMPORT, "tier": "auto_notify", "until": "tomorrow"}
    with pytest.raises(RuntimeError):
        configured(tmp_path, {"rules": [raw]}).qualified_source_revision()
