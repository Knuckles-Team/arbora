"""The proof of one approval that a connector redeems at arbora (ARBORA-FLEET-R103).

A connector cannot see who approved a call. arbora therefore sends a proof with the
call, and the connector asks arbora before it acts. A proof belongs to one running call:
its plan, tenant, connector, tool, arguments and caller. It is used up by the first
redemption, and it ends with the call. The durable record is an engine control lease
that only counts with the mark of this process, so a restart voids every open proof.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import secrets
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Protocol

from arbora.api.domain.fleet.approval_proof_models import (
    ApprovedPlan,
    ProofRefused,
    Redeemed,
    RedeemRequest,
)
from arbora.core.answer_json import answer_default
from arbora.security.connector_identity import ConnectorEntry, ConnectorIdentities

__all__ = ["PROOF_LEASE_KIND", "ApprovalProofs", "ApprovalUse", "Deployed"]

PROOF_LEASE_KIND = "connector.approval_proof"
PROOF_ID_PREFIX = "connector_approval_proof:"

logger = logging.getLogger(__name__)


def _now_ms() -> int:
    return int(time.time() * 1000)


class Approval(Protocol):
    """The answer of the one check that a person approved a plan."""

    person: str
    subject: str
    sole_approver: bool

    @property
    def standing(self) -> bool: ...


class Leases(Protocol):
    async def issue(self, **request: Any) -> Mapping[str, Any]: ...

    async def get(self, *, tenant: str, lease_id: str) -> Mapping[str, Any] | None: ...

    async def transition(self, **request: Any) -> Mapping[str, Any]: ...


class Deployed(Protocol):
    """The connector that one approval is for, as it was when the call began."""

    @property
    def connector(self) -> str: ...

    @property
    def digest(self) -> str: ...

    def matches(self, registration: Any) -> bool: ...


@dataclass(frozen=True, slots=True)
class _Open:
    lease_id: str
    grant: Mapping[str, Any]
    entry: Deployed
    plan: ApprovedPlan
    deadline_ms: int


#: The fields that a connector sends back exactly as it received them.
_ECHOED = ("approval_id", "tenant", "connector", "tool", "digest", "caller")


@dataclass(kw_only=True, eq=False)
class ApprovalUse:
    """The one way in which the approval of a running call is used up, once and durably."""

    leases: Leases
    #: The durable registration from the engine, not the copy in memory.
    registration: Callable[[str], Awaitable[Any]]
    #: Raises unless a person approved the plan.
    approved: Callable[[ApprovedPlan], Awaitable[Approval]]
    clock_ms: Callable[[], int] = _now_ms
    _key: bytes = field(
        init=False, repr=False, default_factory=lambda: secrets.token_bytes(32)
    )

    async def _issue(
        self,
        plan: ApprovedPlan,
        entry: Deployed | None,
        tool: str,
        arguments: Mapping[str, Any],
        lifetime_s: int,
    ) -> tuple[_Open, str]:
        """Write the one record of the approval; a second one of the plan is refused."""
        from scion_sdk.mcp.approval import call_digest

        if entry is None or not entry.matches(await self.registration(entry.connector)):
            raise ProofRefused("POLICY_DENIED", "not the deployed connector")
        now = self.clock_ms()
        deadline = now + lifetime_s * 1000
        evidence = secrets.token_urlsafe(32)
        lease_id = PROOF_ID_PREFIX + hashlib.sha256(plan.plan_ref.encode()).hexdigest()
        grant: dict[str, Any] = {
            "approval_id": plan.approval_id,
            "plan_ref": plan.plan_ref,
            "tenant": plan.tenant,
            "connector": entry.connector,
            "tool": tool,
            "digest": call_digest(tool, arguments),
            "caller": plan.caller,
            "expires_at": _rfc3339(deadline),
            "evidence_sha256": _sha256(evidence),
            "entry_digest": entry.digest,
        }
        grant["mark"] = self._mark(lease_id, plan.tenant, grant)
        answer = await self.leases.issue(
            tenant=plan.tenant,
            lease_id=lease_id,
            kind=PROOF_LEASE_KIND,
            grant=grant,
            issued_at_ms=now,
            expires_at_ms=deadline,
            hard_expires_at_ms=deadline,
            idempotency_key=f"issue:{secrets.token_hex(16)}",
        )
        if answer.get("outcome") != "issued":
            raise ProofRefused("APPROVAL_REQUIRED", "the approval already has a proof")
        return _Open(lease_id, grant, entry, plan, deadline), evidence

    async def _use(self, found: _Open, redemption_id: str) -> Redeemed:
        """Use the record up and say who approved the call."""
        lease = await self._own_record(found)
        await self._require_deployed(found)
        approval = await self._person(found)
        await self._consume(found, lease)
        # A hold set in between still counts; the approval stays used up.
        await self._require_deployed(found)
        return Redeemed(
            approval_id=found.plan.approval_id,
            redemption_id=redemption_id,
            approver=approval.subject,
            person=approval.person,
            # A person approves an own request only as the one who may approve.
            own_approval=approval.sole_approver,
            sole_approver_in_person=approval.sole_approver,
            standing_approval=approval.standing,
        )

    async def _own_record(self, found: _Open) -> Mapping[str, Any]:
        """The engine's record, when this process wrote exactly this one."""
        try:
            lease = await self.leases.get(
                tenant=found.plan.tenant, lease_id=found.lease_id
            )
        except Exception as exc:
            raise ProofRefused("APPROVAL_REQUIRED", "record unreadable") from exc
        grant = lease.get("grant") if isinstance(lease, Mapping) else None
        if not isinstance(lease, Mapping) or not isinstance(grant, Mapping):
            raise ProofRefused("APPROVAL_REQUIRED", "no record")
        mark = self._mark(found.lease_id, found.plan.tenant, grant)
        genuine = (
            lease.get("kind") == PROOF_LEASE_KIND
            and hmac.compare_digest(mark, str(grant.get("mark") or ""))
            and dict(grant) == dict(found.grant)
        )
        if not genuine or lease.get("status") != "active":
            raise ProofRefused("APPROVAL_REQUIRED", "the record is not ours or spent")
        return lease

    async def _require_deployed(self, found: _Open) -> None:
        try:
            registration = await self.registration(found.entry.connector)
        except Exception as exc:
            raise ProofRefused("APPROVAL_REQUIRED", "registration unreadable") from exc
        if not found.entry.matches(registration):
            raise ProofRefused("APPROVAL_REQUIRED", "not the deployed connector")

    async def _person(self, found: _Open) -> Approval:
        try:
            return await self.approved(found.plan)
        except Exception as exc:
            raise ProofRefused("APPROVAL_REQUIRED", "no approval of a person") from exc

    async def _consume(self, found: _Open, lease: Mapping[str, Any]) -> None:
        if not await self._transition(found, int(lease["revision"]), "consumed"):
            raise ProofRefused("APPROVAL_REQUIRED", "the record is spent")

    async def _void(self, issued: _Open) -> None:
        """End the record of a call that nobody redeemed. The proof is dead already."""
        try:
            lease = await self._own_record(issued)
            await self._transition(issued, int(lease["revision"]), "revoked")
        except Exception:
            logger.warning("an unused approval proof kept its record", exc_info=True)

    async def _transition(self, proof: _Open, revision: int, to: str) -> bool:
        try:
            answer = await self.leases.transition(
                tenant=proof.plan.tenant,
                lease_id=proof.lease_id,
                expected_revision=revision,
                to=to,
                idempotency_key=f"{to}:{secrets.token_hex(16)}",
            )
        except Exception:  # an unknown outcome is no yes
            logger.warning("an approval proof was not settled", exc_info=True)
            return False
        return isinstance(answer, Mapping) and answer.get("outcome") == "applied"

    def _mark(self, lease_id: str, tenant: str, grant: Mapping[str, Any]) -> str:
        fields = {key: value for key, value in grant.items() if key != "mark"}
        text = json.dumps(
            [PROOF_LEASE_KIND, lease_id, tenant, fields],
            sort_keys=True,
            default=answer_default,
        )
        return hmac.new(self._key, text.encode(), hashlib.sha256).hexdigest()


@dataclass(kw_only=True, eq=False)
class ApprovalProofs(ApprovalUse):
    """Issues, redeems and voids the proofs of the running calls of this process."""

    identities: ConnectorIdentities
    #: Proofs that nobody redeemed yet, by approval.
    _open: dict[tuple[str, str], _Open] = field(init=False, default_factory=dict)
    #: Calls that still run. An answer is given only while its call runs.
    _running: set[str] = field(init=False, default_factory=set)

    def covers(self, tenant: str, connector: str) -> bool:
        """Whether ``connector`` has an identity and so gets proofs."""
        return self.identities.entry(tenant, connector) is not None

    @asynccontextmanager
    async def opened(
        self,
        plan: ApprovedPlan,
        connector: str,
        tool: str,
        arguments: Mapping[str, Any],
        *,
        lifetime_s: int,
    ) -> AsyncIterator[str]:
        """The reference one call carries. It is void when the block ends.

        Raises:
            ProofRefused: the running connector is not the deployed one, or the
                approval already has a proof.
        """
        entry = self.identities.entry(plan.tenant, connector)
        issued, evidence = await self._issue(plan, entry, tool, arguments, lifetime_s)
        key = (plan.tenant, plan.approval_id)
        self._running.add(issued.lease_id)
        self._open[key] = issued
        try:
            yield _reference(issued.grant, evidence)
        finally:
            self._running.discard(issued.lease_id)
            if self._open.pop(key, None) is not None:
                await self._void(issued)

    async def redeem(self, entry: ConnectorEntry, request: RedeemRequest) -> Redeemed:
        """Use up one proof and say who approved the call.

        The first redemption that names the proof correctly uses it up, whatever
        follows. ``entry`` is the verified identity of the connector that asks.

        Raises:
            ProofRefused: always ``APPROVAL_REQUIRED``; ``reason`` is for the log.
        """
        key = (request.tenant, request.approval_id)
        found = self._open.get(key)
        reason = _mismatch(found, entry, request, self.clock_ms())
        if found is None or reason:
            raise ProofRefused("APPROVAL_REQUIRED", reason)
        del self._open[key]  # no await since the read: exactly one redemption gets here
        answer = await self._use(found, request.redemption_id)
        if found.lease_id not in self._running:
            raise ProofRefused("APPROVAL_REQUIRED", "the call has ended")
        return answer


def _mismatch(
    found: _Open | None, entry: ConnectorEntry, request: RedeemRequest, now_ms: int
) -> str:
    """Why ``request`` does not name an open proof of ``entry``; empty when it does."""
    if found is None:
        return "no open proof"
    if entry != found.entry or found.entry.digest != found.grant["entry_digest"]:
        return "another connector"
    if now_ms >= found.deadline_ms:
        return "expired"
    sent = request.model_dump()
    fields = all(sent[name] == found.grant[name] for name in _ECHOED)
    evidence = hmac.compare_digest(
        _sha256(request.evidence), found.grant["evidence_sha256"]
    )
    same_end = request.expires_at == found.grant["expires_at"]
    return "" if fields and evidence and same_end else "another call"


def _reference(grant: Mapping[str, Any], evidence: str) -> str:
    """The proof as the connector receives it."""
    fields = {name: grant[name] for name in (*_ECHOED, "expires_at")}
    return json.dumps({**fields, "evidence": evidence}, sort_keys=True)


def _sha256(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _rfc3339(at_ms: int) -> str:
    return datetime.fromtimestamp(at_ms / 1000, UTC).isoformat(timespec="milliseconds")
