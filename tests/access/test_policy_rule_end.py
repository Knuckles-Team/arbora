"""A policy rule with an end stops by itself, and the default decides again."""

from __future__ import annotations

from datetime import UTC, datetime
from functools import partial
from typing import Any

import pytest

from arbora.access import action_policy as ap
from arbora.access.action_rules import StoredRules

pytestmark = pytest.mark.spec("ARBORA-IDENTITY-R019.10")

NOW = 1_790_000_000.0
IMPORT = "connector_pack_import"
DAY = 24 * 3600
YEAR_9999 = "9999-12-31T00:00:00+00:00"


def _at(seconds: float) -> str:
    return datetime.fromtimestamp(seconds, UTC).isoformat()


def _window(until: Any, cap: int = 20) -> dict[str, Any]:
    """The rules of a rollout: a wide rule with an end before the permanent one."""
    rule = {"kind": IMPORT, "target": "agent-*", "tier": "auto_notify"}
    wide = {"blast_radius": {"max_targets": cap, "window_s": 3600}, "until": until}
    return {"rules": [{**rule, **wide}, rule]}


def _audit(ledger: list[dict[str, Any]], decision: ap.ActionDecision) -> str:
    row = {"target": decision.request.target, "decision": decision.decision}
    ledger.append({**row, "ts": ap._now()})
    return f"decision-{len(ledger)}"


def _policy(
    monkeypatch: pytest.MonkeyPatch, document: dict[str, Any]
) -> tuple[Any, list[dict[str, Any]]]:
    """A policy over ``document`` whose ledger and approvals live in memory."""
    policy = ap.ActionPolicy(engine=object())
    ledger: list[dict[str, Any]] = []
    monkeypatch.setattr(
        policy, "_rule_inputs", lambda _source: (_defaults(document), StoredRules())
    )
    monkeypatch.setattr(
        policy, "_recent_decisions", lambda _kind, _since=0.0: list(ledger)
    )
    monkeypatch.setattr(policy, "_audit", partial(_audit, ledger))
    monkeypatch.setattr(policy, "_granted_approval_id", lambda _request, **_kw: None)
    monkeypatch.setattr(policy, "queue_approval", lambda _request, **_kw: "approval-1")
    monkeypatch.setattr(policy, "_notify", lambda _text: None)
    return policy, ledger


def _defaults(document: dict[str, Any]) -> dict[str, Any]:
    cap = {"max_targets": 3, "window_s": 3600}
    return {"defaults": {"tier": "approval_required", "blast_radius": cap}, **document}


def _allowed(policy: Any, _ledger: list[dict[str, Any]], count: int) -> int:
    """How many of ``count`` different connectors the policy lets through."""
    requests = (
        ap.ActionRequest(kind=IMPORT, target=f"agent-{number}", source="test")
        for number in range(count)
    )
    return sum(policy.decide(request).allowed for request in requests)


def test_a_rule_with_an_end_stops_by_itself(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ap, "_now", lambda: NOW)
    policy, ledger = _policy(monkeypatch, _window(_at(NOW + 60)))
    assert _allowed(policy, ledger, 25) == 20  # the group ends, the rest is held

    monkeypatch.setattr(ap, "_now", lambda: NOW + 60)  # the end itself is outside
    ledger.clear()
    assert _allowed(policy, ledger, 25) == 3  # the default cap decides again


@pytest.mark.parametrize(
    "until",
    ["tomorrow", "2026-12-22T10:00:00", 1790000000, "", _at(NOW + 31 * DAY), YEAR_9999],
)
def test_an_end_that_is_refused_widens_nothing(
    monkeypatch: pytest.MonkeyPatch, until: Any
) -> None:
    monkeypatch.setattr(ap, "_now", lambda: NOW)
    raw = {"kind": IMPORT, "tier": "auto_notify", "until": until}
    rule = ap._coerce_rule(raw, origin="file")
    assert rule is not None
    assert (rule.tier, rule.until) == (ap.TIER_APPROVAL, None)


@pytest.mark.parametrize("tier", ["forbidden", "approval_required"])
@pytest.mark.parametrize("until", [_at(NOW + 60), "tomorrow"])
def test_a_rule_that_restricts_never_ends(
    monkeypatch: pytest.MonkeyPatch, tier: str, until: str
) -> None:
    monkeypatch.setattr(ap, "_now", lambda: NOW)
    rule = {"kind": IMPORT, "target": "agent-*", "tier": tier, "until": until}
    behind = {"kind": IMPORT, "target": "*", "tier": "auto"}
    policy, ledger = _policy(monkeypatch, {"rules": [rule, behind]})
    assert _allowed(policy, ledger, 2) == 0
    monkeypatch.setattr(ap, "_now", lambda: NOW + 120)
    assert _allowed(policy, ledger, 2) == 0


WIDER = {
    "more targets": {"max_targets": 20, "window_s": 3600},
    "no limit": {"max_targets": 0, "window_s": 3600},
    "a negative count": {"max_targets": -1, "window_s": 3600},
    "a very short window": {"max_targets": 3, "window_s": 1},
    "a window in words": {"max_targets": 3, "window_s": "x"},
    "a window that is no number": {"max_targets": 3, "window_s": "nan"},
    "an endless window": {"max_targets": 3, "window_s": "inf"},
    "a negative window": {"max_targets": 3, "window_s": -1},
    "a count in words": {"max_targets": "many", "window_s": 3600},
}


@pytest.mark.parametrize("until", [None, "tomorrow", YEAR_9999])
@pytest.mark.parametrize("cap", WIDER.values(), ids=WIDER)
def test_a_wider_cap_without_an_end_does_not_apply(
    monkeypatch: pytest.MonkeyPatch, until: Any, cap: dict[str, Any]
) -> None:
    clock = [NOW]

    def tick() -> float:
        clock[0] += 0.5  # the imports of a rollout do not come at one moment
        return clock[0]

    monkeypatch.setattr(ap, "_now", tick)
    document = _window(until)
    document["rules"][0]["blast_radius"] = cap
    policy, ledger = _policy(monkeypatch, document)
    assert _allowed(policy, ledger, 25) == 3  # the permanent rule, with the default cap

    del document["rules"][1]
    policy, ledger = _policy(monkeypatch, document)
    assert _allowed(policy, ledger, 25) == 0  # no other rule: each import asks


@pytest.mark.parametrize("window_s", ["x", "nan", "inf", 0, -1])
def test_a_cap_that_cannot_be_read_admits_nothing(
    monkeypatch: pytest.MonkeyPatch, window_s: Any
) -> None:
    monkeypatch.setattr(ap, "_now", lambda: NOW)
    document = _window(_at(NOW + 60))
    document["rules"][0]["blast_radius"]["window_s"] = window_s
    policy, ledger = _policy(monkeypatch, document)
    assert _allowed(policy, ledger, 5) == 0


def test_a_narrower_cap_needs_no_end(monkeypatch: pytest.MonkeyPatch) -> None:
    policy, ledger = _policy(monkeypatch, _window(None, 2))
    assert _allowed(policy, ledger, 25) == 2


@pytest.mark.parametrize(
    ("tier", "until"),
    [
        ("auto_notify", "tomorrow"),
        ("auto_notify", YEAR_9999),
        ("forbidden", "2026-01-01T00:00:00+00:00"),
        ("approval_required", "2026-01-01T00:00:00+00:00"),
    ],
)
def test_a_configured_policy_with_a_refused_end_is_refused(
    tmp_path: Any, tier: str, until: str
) -> None:
    from arbora.access.action_policy_source import _validate_rule
    from tests.access.test_action_policy_source import _policy as configured

    raw = {"kind": IMPORT, "tier": tier, "until": until}
    with pytest.raises(RuntimeError, match="Refused end"):
        _validate_rule(raw)
    # The source names no detail to a caller, and it gives no revision.
    with pytest.raises(RuntimeError):
        configured(tmp_path, {"rules": [raw]}).qualified_source_revision()
