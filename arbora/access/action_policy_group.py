"""Judge several actions together: one read of what they share, one write of the audit.

Every action is still judged on its own by :class:`ActionPolicy`, in order, and gets its
own ledger row and receipt. Only the reads are shared: the stored rules, each ledger and
the granted approvals are read once for the group (ARBORA-FLEET-R041.17.5).
"""

from __future__ import annotations

import logging
import math
import uuid
from collections.abc import Collection, Sequence
from typing import Any

from arbora.access.action_policy import (
    ACTION_DECISION_LABEL,
    ActionDecision,
    ActionPolicy,
    ActionRequest,
    LedgerUnreadable,
    action_decision_record,
)
from arbora.access.action_rules import StoredRules
from arbora.unique_records import create_records

logger = logging.getLogger(__name__)

__all__ = ["decide_group"]


def decide_group(
    policy: ActionPolicy, requests: Sequence[ActionRequest]
) -> list[ActionDecision]:
    """One decision for each request, in order; a denied one denies no other."""
    group = _Group(policy)
    decisions = [group.judge(request) for request in requests]
    group.record(decisions)
    return [group._finish_decision(decision) for decision in decisions]


#: The place of a ledger that the group has not read.
_NOT_READ = (math.inf, None)


def _with_spent(
    stored: list[dict[str, Any]] | LedgerUnreadable, spent: list[dict[str, Any]]
) -> list[dict[str, Any]] | LedgerUnreadable:
    """The stored rows and those of the group itself; an unreadable ledger stays one."""
    return stored if isinstance(stored, LedgerUnreadable) else [*stored, *spent]


class _Group(ActionPolicy):
    """The policy of the host with the shared reads kept for one group."""

    def __init__(self, policy: ActionPolicy) -> None:
        self.__dict__.update(policy.__dict__)
        self._stored: StoredRules | None = None
        #: Kind to the time that the read went back to, and what it found.
        self._ledgers: dict[
            str, tuple[float, list[dict[str, Any]] | LedgerUnreadable]
        ] = {}
        #: Kind to what the group itself admitted, which is not stored yet.
        self._spent: dict[str, list[dict[str, Any]]] = {}
        self._granted: frozenset[str] | None = None
        self._audit_ids: dict[int, str | None] = {}

    def stored_rules(self) -> StoredRules:
        if self._stored is None:
            self._stored = super().stored_rules()
        return self._stored

    def _recent_decisions(
        self, kind: str, since: float = 0.0
    ) -> list[dict[str, Any]] | LedgerUnreadable:
        if since < self._ledgers.get(kind, _NOT_READ)[0]:
            self._ledgers[kind] = (since, super()._recent_decisions(kind, since))
        return _with_spent(self._ledgers[kind][1], self._spent.get(kind, []))

    def _granted_approval_id(
        self, request: ActionRequest, *, spend: bool = False
    ) -> str | None:
        if request.digest() not in self._closed_approvals():
            return None
        return super()._granted_approval_id(request, spend=spend)

    def _closed_approvals(self) -> Collection[str]:
        """The approvals the group may hold, read once; no host port means none."""
        if self._granted is None:
            approvals = self._approval_port()
            # Unreadable approvals raise, and the judgement of every request refuses.
            self._granted = approvals.closed_digests() if approvals else frozenset()
        return self._granted

    def judge(self, request: ActionRequest) -> ActionDecision:
        """Judge one request; the next one of the group sees the budget it spent."""
        decision = self._judge(request)
        row = action_decision_record(decision)
        spent = {"target": row["target"], "decision": row["decision"]}
        self._spent.setdefault(request.kind, []).append(
            {**spent, "ts": row["decided_unix"]}
        )
        return decision

    def record(self, decisions: Sequence[ActionDecision]) -> None:
        """Write the ledger rows together; a row that is missing authorizes nothing."""
        if self.engine is None or not decisions:
            return
        ids = [f"action_decision:{uuid.uuid4().hex}" for _ in decisions]
        rows = [
            (row_id, action_decision_record(decision))
            for row_id, decision in zip(ids, decisions, strict=True)
        ]
        try:
            created = create_records(self.engine, ACTION_DECISION_LABEL, rows)
        except Exception:  # missing audit evidence cannot authorize
            logger.warning("action_policy: audit write failed", exc_info=True)
            created = [False] * len(rows)
        self._audit_ids = {
            id(decision): {True: row_id, False: None}[done]
            for decision, row_id, done in zip(decisions, ids, created, strict=True)
        }

    def _audit(self, decision: ActionDecision) -> str | None:
        if id(decision) in self._audit_ids:
            return self._audit_ids[id(decision)]
        return super()._audit(decision)
