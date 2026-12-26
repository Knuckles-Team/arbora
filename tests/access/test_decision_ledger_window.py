"""A budget counts every admitted action of its window, or it is spent (ARBORA-FLEET-R015)."""

from __future__ import annotations

from typing import Any

import pytest

from arbora.access import action_policy as ap
from arbora.access.action_policy_group import _Group
from arbora.access.action_policy_limits import longest_window

pytestmark = pytest.mark.spec("ARBORA-FLEET-R015")

REQUEST = ap.ActionRequest(kind="restart", target="web", source="test")
HOUR = {"max": 2, "window_s": 3600}


class _Ledger:
    """An engine that gives the oldest rows first, as one without an order may do."""

    def __init__(self, ages: list[float], decision: str = "allow") -> None:
        now = ap._now()
        self.rows = [
            {"target": "web", "decision": decision, "ts": now - age}
            for age in sorted(ages, reverse=True)
        ]
        self.reads = 0

    def query_cypher(self, query: str, params: dict[str, Any]) -> list[Any]:
        if "count(d)" in query:
            return [{"n": 0}]
        self.reads += 1
        admitted = {params["allowed"], params["notified"]}
        limit = int(query.rpartition("LIMIT ")[2])
        return [
            row
            for row in self.rows
            if row["ts"] >= params["since"] and row["decision"] in admitted
        ][:limit]


def _policy(ledger: _Ledger) -> ap.ActionPolicy:
    return ap.ActionPolicy(engine=ledger)


def test_many_old_actions_hide_no_recent_one() -> None:
    old = [7200.0 + n for n in range(ap._LEDGER_SCAN_LIMIT)]
    assert _policy(_Ledger([*old, 1.0, 2.0]))._rate_exceeded(REQUEST, HOUR)
    assert not _policy(_Ledger([*old, 1.0]))._rate_exceeded(REQUEST, HOUR)


def test_a_window_that_cannot_be_counted_is_spent() -> None:
    policy = _policy(_Ledger([1.0] * ap._LEDGER_SCAN_LIMIT))
    recent = policy._recent_decisions("restart")
    assert isinstance(recent, ap.LedgerUnreadable) and "not countable" in recent.reason
    assert policy._rate_exceeded(REQUEST, {"max": 10**6, "window_s": 3600})
    assert policy._blast_exceeded(REQUEST, {"max_targets": 10**6, "window_s": 3600})


def test_refused_actions_use_up_nothing() -> None:
    refused = _Ledger([1.0] * ap._LEDGER_SCAN_LIMIT, decision="deny")
    assert _policy(refused)._recent_decisions("restart") == []


def test_a_group_reads_once_and_again_for_a_longer_window() -> None:
    ledger = _Ledger([1.0, 7200.0])
    group: Any = _Group(_policy(ledger))
    group._spent["restart"] = [{"target": "web", "decision": "allow", "ts": ap._now()}]
    hour = ap._now() - 3600
    assert len(group._recent_decisions("restart", hour)) == 2
    assert len(group._recent_decisions("restart", hour + 1)) == 2
    assert ledger.reads == 1
    assert len(group._recent_decisions("restart", 0.0)) == 3
    assert ledger.reads == 2


def test_an_unreadable_window_goes_back_to_the_beginning() -> None:
    assert longest_window({"window_s": 60}, {"window_s": 7200}, {}) == 7200
    assert longest_window({}, {"window_s": "soon"}) == float("inf")
