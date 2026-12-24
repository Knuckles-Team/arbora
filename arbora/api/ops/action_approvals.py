"""Approvals of the operational action policy (ARBORA-IDENTITY-R019.8, ARBORA-OPS-R918.15).

The action policy is synchronous and holds actions that no plan describes. This port files
such an action as an approval item and answers whether a person approved exactly it. Filing,
judging and spending all run as the process identity; the caller's session only says who
proposes the action and in which tenant.
"""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import Callable, Mapping
from typing import Any

from arbora.access.approval_decision import ApprovalRefusal
from arbora.access.approval_leases import (
    ACTION_APPROVAL_KIND,
    APPROVAL_ID_PREFIX,
    APPROVAL_LIFETIME_MS,
)
from arbora.api.errors import EngineRefusal
from arbora.api.invoke.approval_rules import OPERATOR_ROLE
from arbora.api.ops.approval_host import Approvals
from arbora.epistemic import run_blocking
from arbora.run_origin import asked_over
from arbora.security.proposer import proposer_of
from arbora.security.run_tool_subset import asking_run_item

__all__ = ["SPENT_NAMESPACE", "ActionApprovals"]

#: Which approvals were used already, in the process identity's own key space.
SPENT_NAMESPACE = "approval.spent"
#: Most pages one listing follows; a page holds at most 100 items.
_MAX_PAGES = 64
#: The content of an action that a used approval has to repeat exactly.
_ACTION = ("kind", "target", "request_digest", "actor_id", "params_json", "source")


class ActionApprovals:
    """The action policy's view of the host's one approval check."""

    def __init__(
        self,
        approvals: Approvals,
        *,
        leases: Any,
        spent: Callable[[str], Any],
        session: Callable[[], Any],
        clock_ms: Callable[[], int] = lambda: int(time.time() * 1000),
    ) -> None:
        self._approvals = approvals
        self._leases = leases
        self._spent = spent
        self._session = session
        self._clock_ms = clock_ms

    def file(self, action: Mapping[str, Any]) -> str:
        """File ``action`` for approval, or return its item that is already open."""
        session = self._session()
        # Read here: the engine call below runs in another thread.
        way = {"asked_over": asked_over(session), "asked_by_run": asking_run_item()}
        return run_blocking(lambda: self._file(session, action, way))

    def granted(self, action: Mapping[str, Any], *, spend: bool) -> str | None:
        """The item by which a person approved exactly ``action``.

        One approval allows one execution: with ``spend`` the item is claimed, and only one
        caller gets it. Without it nothing is claimed.
        """
        tenant = str(self._session().tenant)
        return run_blocking(lambda: self._granted(tenant, action, spend))

    def closed_digests(self) -> frozenset[str]:
        """The request digests of the approved items; only :meth:`granted` judges one."""
        tenant = str(self._session().tenant)
        found = run_blocking(lambda: self._listed(tenant, "consumed", None))
        grants = (lease.get("grant") or {} for lease in found)
        return frozenset(str(grant.get("request_digest") or "") for grant in grants)

    async def _items(
        self, tenant: str, action: Mapping[str, Any], status: str
    ) -> list[Mapping[str, Any]]:
        match = {"request_digest": action["request_digest"]}
        return await self._listed(tenant, status, match)

    async def _listed(
        self, tenant: str, status: str, match: Mapping[str, Any] | None
    ) -> list[Mapping[str, Any]]:
        found: list[Mapping[str, Any]] = []
        cursor = None
        for _ in range(_MAX_PAGES):
            page = await self._leases.list(
                tenant=tenant,
                kind=ACTION_APPROVAL_KIND,
                status=status,
                grant_match=match,
                cursor=cursor,
                limit=100,
            )
            found.extend(page.get("leases") or ())
            cursor = page.get("next_cursor")
            if not cursor:
                break
        return found

    async def _file(
        self, session: Any, action: Mapping[str, Any], way: Mapping[str, str]
    ) -> str:
        tenant = str(session.tenant)
        now_ms = self._clock_ms()
        for lease in await self._items(tenant, action, "active"):
            if now_ms < int(lease["expires_at_ms"]) and await self._is_of(
                tenant, lease, action
            ):
                return str(lease["lease_id"])
        approval_id = f"{APPROVAL_ID_PREFIX}{uuid.uuid4().hex}"
        proposer, kind = proposer_of(session)
        grant = {
            **action,
            "proposer": proposer,
            "proposer_kind": kind,
            **way,
            "approver_roles": [OPERATOR_ROLE],
        }
        await self._approvals.file(
            tenant, approval_id, grant, lifetime_ms=APPROVAL_LIFETIME_MS
        )
        return approval_id

    async def _is_of(
        self, tenant: str, lease: Mapping[str, Any], action: Mapping[str, Any]
    ) -> bool:
        """Whether ``lease`` is an open item this process filed for ``action``."""
        try:
            await self._approvals.check_open(tenant, lease)
        except ApprovalRefusal:
            return False
        return _same(lease["grant"], action)

    async def _granted(
        self, tenant: str, action: Mapping[str, Any], spend: bool
    ) -> str | None:
        for lease in await self._items(tenant, action, "consumed"):
            approval_id = str(lease["lease_id"])
            try:
                _done, request = await self._approvals.approved(tenant, approval_id)
            except ApprovalRefusal:
                continue
            if _same(request.grant, action) and (
                not spend or await self._claim(tenant, approval_id)
            ):
                return approval_id
        return None

    async def _claim(self, tenant: str, approval_id: str) -> bool:
        """Claim the one execution ``approval_id`` allows; true for exactly one caller."""
        keys = self._spent(tenant)
        address = {"namespace": SPENT_NAMESPACE, "key": approval_id}
        claim = json.dumps({"claim": uuid.uuid4().hex, "at_ms": self._clock_ms()})
        key = f"approval-spent:{approval_id}:{uuid.uuid4().hex}"
        await _leave_mark(keys, address, claim, key)
        return await _mark(keys, address) in (claim, claim.encode(), json.loads(claim))


async def _leave_mark(keys: Any, address: dict[str, str], claim: str, key: str) -> None:
    write = {**address, "expected_version": 0, "new": claim}
    try:
        await keys.send("KvCas", write, key)
    except EngineRefusal:
        # Another caller may have left a mark at the same time. Only a mark that
        # stands says so; without one the refusal had another cause.
        if await _mark(keys, address) is None:
            raise


async def _mark(keys: Any, address: dict[str, str]) -> Any:
    answer = await keys.send("KvGet", address)
    return answer.get("value") if isinstance(answer, Mapping) else None


def _same(grant: Mapping[str, Any], action: Mapping[str, Any]) -> bool:
    return all(grant.get(name) == action.get(name) for name in _ACTION)
