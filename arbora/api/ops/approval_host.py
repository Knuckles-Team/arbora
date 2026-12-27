"""The one call every reader of an approval item makes (ARBORA-OPS-R918.15).

A reader names an item. This module finds what the item has to say, asks the gate as it is
now and hands both to :class:`~arbora.access.approval_decision.ApprovalAuthority`. No reader
looks at the state of the lease itself; a structural test keeps it that way.
"""

from __future__ import annotations

import asyncio
import copy
import dataclasses
import time
from collections import defaultdict
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any

from arbora.access.approval_decision import (
    ApprovalAuthority,
    ApprovalRefusal,
    Approved,
    Gate,
    Way,
    grant_refusal,
    is_directory_id,
)
from arbora.access.approval_leases import ACTION_APPROVAL_KIND
from arbora.access.asking_run import RUN_ENDED, RUN_UNFINISHED, run_did_not_finish
from arbora.access.bypass_approvals import BypassApprovals
from arbora.api.invoke.approval_rules import OPERATOR_ROLE
from arbora.api.invoke.attended import approval_factor
from arbora.api.invoke.gate_class import (
    MAX_EXPIRY_MS,
    GateReader,
    GateResolution,
    GateUnreadable,
    NoCommonRole,
    current_gate,
)
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.invoke.plan import PlanBinding, approval_grant, deciding_gate
from arbora.api.invoke.plan_refusals import approval_id_for
from arbora.api.invoke.steps import LOCAL_PAGE
from arbora.api.ops.approval_ports import ExpectedGrants

__all__ = [
    "Approvals",
    "Request",
    "acts_as_person",
    "approvals_of",
    "item_of_plan",
    "refused",
    "with_approvals",
]


#: Refusals that say nothing about the item itself yet.
_NO_ANSWER_YET = frozenset(
    {
        "approval_pending",
        "approval_gate_unreadable",
        "directory_unreadable",
        "record_guard_unreadable",
    }
)


@dataclass(frozen=True, slots=True)
class Request:
    """What an approval item asks for, computed or read from the process's own record."""

    proposer: str
    gate: Gate
    grant: Mapping[str, Any]
    #: When the engine consumed the plan of this item; ``None`` while it is open.
    consumed_at_ms: int | None = None


def item_of_plan(idempotency_key: str | None) -> str | None:
    """The item of a plan-confirmed dispatch, or ``None`` for any other call."""
    key = idempotency_key or ""
    return (
        approval_id_for(key.removeprefix("plan:")) if key.startswith("plan:") else None
    )


def with_approvals(
    services: Any, authority: ApprovalAuthority | None, **ports: Any
) -> Any:
    """``services`` with the approval check bound, over the gate they already read."""
    if authority is None:
        return services
    bound = Approvals(authority, gate_reader=services.gate_reader, **ports)
    return dataclasses.replace(services, approvals=bound)


def approvals_of(context: Any) -> Approvals:
    """The host's one approval check; an unbound one refuses every approval."""
    bound = getattr(getattr(context, "operation_services", None), "approvals", None)
    if bound is None:
        raise OperationRefused(
            "APPROVAL_REQUIRED",
            {
                "reason": "approval_authority_unavailable",
                "next_step": "an operator binds the engine's identity directory",
            },
        )
    return bound


#: What a sign-in for the one approval changes; every other reason stays.
_SIGN_IN_HELPS = frozenset({"second_factor_too_old", "approval_client_unknown"})


#: Why a sign-in can not open a payment, and what to do about it.
_NO_FACTOR = (
    "second_factor_not_set_up",
    "set up a second factor at your sign-in provider and name it in ARBORA_CONFIRM_ACR "
    "or ARBORA_CONFIRM_AMR",
)


def _sign_in_proves_a_factor() -> bool:
    """Whether the installation names what a second factor is (ARBORA-OPS-R918.12.4)."""
    from arbora.identity.plan_sign_in import required

    return bool(required().demands)


def _next_for(
    refusal: ApprovalRefusal, lease: Mapping[str, Any], caller: Any, request: Request
) -> ApprovalRefusal:
    """``refusal`` with the page where the person can go on (ARBORA-OPS-R918.12.3).

    A session of arbora's own sign-in has a second factor already.
    """
    helps = refusal.reason in _SIGN_IN_HELPS and caller.credential_kind == "bearer"
    if not helps:
        return refusal
    if request.gate.money and not _sign_in_proves_a_factor():
        return ApprovalRefusal(refusal.code, *_NO_FACTOR)
    return refusal.at_page(f"/console/approve/{lease.get('lease_id')}")


def _factor_of(caller: Any, lease: Mapping[str, Any], request: Request) -> int | None:
    """When the person proved it is them."""
    money = request.gate.money
    found = approval_factor(caller, str(lease.get("lease_id")), money=money)
    by_page = getattr(caller, "confirmation", None) is not None
    weak = money and by_page and not _sign_in_proves_a_factor()
    return None if weak else found


def refused(refusal: ApprovalRefusal, **details: Any) -> OperationRefused:
    """The served refusal of an approval that does not count."""
    return OperationRefused(refusal.code, {**refusal.details(), **details})


def _binding_of(stored: Mapping[str, Any]) -> PlanBinding | None:
    """The plan a stored grant describes, or ``None`` when a part of it is missing."""
    names = [field.name for field in dataclasses.fields(PlanBinding)]
    if any(name not in stored for name in names):
        return None
    return PlanBinding(**{name: str(stored[name]) for name in names})


def _unchanged(content: dict[str, Any], recorded: Mapping[str, Any]) -> dict[str, Any]:
    """``content``, when the process recorded exactly it; a changed gate shows here."""
    if content != dict(recorded):
        raise ApprovalRefusal("PLAN_MISMATCH", "approval_content_changed")
    return content


def _ended_at(plan: Mapping[str, Any]) -> int | None:
    """When the engine consumed ``plan``; ``None`` while it is open or was revoked."""
    if plan.get("status") in {"active", "revoked"}:
        return None
    return int(plan.get("updated_at_ms") or 0) or None


def acts_as_person(caller: Any) -> bool:
    """A human, or the local person on arbora's own page without sign-in."""
    return caller.principal_kind == "human" or caller.local_way == LOCAL_PAGE


def _known_here(caller: Any) -> bool:
    """Whether arbora itself named this person: its own session, or the lookup at the door."""
    if caller.credential_kind in {"session", "none"}:
        return True
    return is_directory_id(caller.session, caller.principal)


class _AskedOnce:
    """The answers of one list, so that equal questions are asked once.

    A question that failed has no answer: the next one who has it asks again.
    """

    def __init__(self) -> None:
        self._answers: dict[tuple[Any, ...], Any] = {}
        self._turns: defaultdict[tuple[Any, ...], asyncio.Lock] = defaultdict(
            asyncio.Lock
        )

    async def of(
        self, question: tuple[Any, ...], ask: Callable[[], Awaitable[Any]]
    ) -> Any:
        async with self._turns[question]:
            if question not in self._answers:
                self._answers[question] = await ask()
            return self._answers[question]


class _RunsOnce:
    """The records of the runs, each read once."""

    def __init__(self, runs: Any, once: _AskedOnce) -> None:
        self._runs, self._once = runs, once

    async def get(self, **which: Any) -> Any:
        question = ("run", *sorted(which.items()))
        return await self._once.of(question, lambda: self._runs.get(**which))


class Approvals:
    """Resolves approval items for one host."""

    def __init__(
        self,
        authority: ApprovalAuthority,
        *,
        leases: Any,
        plan_lease_kind: str,
        gate_reader: GateReader,
        expected: Callable[[str], ExpectedGrants],
        runs: Any = None,
        clock_ms: Callable[[], int] = lambda: int(time.time() * 1000),
        bypass: BypassApprovals | None = None,
    ) -> None:
        #: What arbora approves in a person's place (R918.29); unbound, nothing.
        self.bypass = bypass
        self._authority = authority
        self._leases = leases
        #: The engine's record of the runs, as arbora's process reads it.
        self._runs = runs
        self._plan_lease_kind = plan_lease_kind
        self._gate_reader = gate_reader
        self._expected = expected
        self._clock_ms = clock_ms

    def for_one_list(self) -> Approvals:
        """This check for the items of one answer (ARBORA-HOST-R053.8).

        Many items stand under one rule or come from one run, and each rule and run is read
        once for all of them. Take a new one for each answer, and none for a decision.
        """
        once, reader = _AskedOnce(), self._gate_reader

        async def gate_reader(subject: str, tenant: str) -> Any:
            return await once.of(
                ("rule", subject, tenant), lambda: reader(subject, tenant)
            )

        one = copy.copy(self)
        one._gate_reader = gate_reader
        one._runs = None if self._runs is None else _RunsOnce(self._runs, once)
        return one

    async def request_of(self, tenant: str, lease: Mapping[str, Any]) -> Request | None:
        """What ``lease`` has to ask for; ``None`` when the process never recorded it.

        Raises:
            ApprovalRefusal: the run that asked did not finish, so nothing is asked any more.
        """
        lease_id = str(lease.get("lease_id") or "")
        recorded = await self._expected(tenant).read(lease_id)
        if recorded is None:
            return None
        request = await self._recorded_request(tenant, recorded)
        # A plan that was used while its run worked was used rightly.
        unused = request is not None and request.consumed_at_ms is None
        if unused and await run_did_not_finish(
            self._runs, tenant, recorded, self._clock_ms()
        ):
            raise ApprovalRefusal("PLAN_EXPIRED", RUN_UNFINISHED, RUN_ENDED)
        return request

    async def _recorded_request(
        self, tenant: str, recorded: Mapping[str, Any]
    ) -> Request | None:
        plan_ref = recorded.get("plan_ref")
        if isinstance(plan_ref, str):
            return await self._request_of_plan(tenant, plan_ref, recorded)
        return Request(
            str(recorded.get("proposer") or ""),
            Gate(
                frozenset(recorded.get("approver_roles") or ()),
                two_person=recorded.get("gate_two_person") is True,
            ),
            recorded,
        )

    async def _request_of_plan(
        self, tenant: str, plan_ref: str, recorded: Mapping[str, Any]
    ) -> Request | None:
        """The request of a plan under the gate of now, as the process recorded it."""
        plan = await self._leases.get(tenant=tenant, lease_id=plan_ref)
        if not isinstance(plan, Mapping) or plan.get("kind") != self._plan_lease_kind:
            return None
        stored = plan.get("grant") or {}
        binding = _binding_of(stored)
        if binding is None:
            return None
        gate = await self._gate_now(
            binding.op_id, str(stored.get("gate_subject") or ""), tenant
        )
        if not gate.asks:
            return None
        gate = gate.for_question(recorded)
        content = _unchanged(approval_grant(plan_ref, binding, gate), recorded)
        return Request(
            str(recorded["proposer"]),
            deciding_gate(binding, gate),
            content,
            _ended_at(plan),
        )

    async def rule_now(self, op_id: str, tenant: str) -> dict[str, Any]:
        """The approval rule of ``op_id`` as it stands, for a person who changes it."""
        gate = await self._gate_now(op_id, "", tenant)
        if gate.source != "engine":
            return {"rule": "none"}
        return {
            "required_role": sorted(gate.approver_roles),
            "quorum": 2 if gate.two_person else 1,
            "gate_class": gate.gate_class,
            "expiry_ms": gate.expires_in_ms,
            "above_every_bypass": gate.by_operator,
        }

    async def _gate_now(self, op_id: str, subject: str, tenant: str) -> GateResolution:
        try:
            gate = await current_gate(self._gate_reader, subject or op_id, tenant)
        except (GateUnreadable, NoCommonRole) as error:
            raise ApprovalRefusal(
                "APPROVAL_REQUIRED", "approval_gate_unreadable"
            ) from error
        return dataclasses.replace(gate, subject=subject)

    async def lease_of(self, tenant: str, approval_id: str) -> Any:
        return await self._leases.get(tenant=tenant, lease_id=approval_id)

    async def approved(self, tenant: str, approval_id: str) -> tuple[Approved, Request]:
        """The person who approved ``approval_id`` and what they approved.

        Raises:
            ApprovalRefusal: the approval does not count, with the next step.
        """
        lease = await self.lease_of(tenant, approval_id)
        if not isinstance(lease, Mapping):
            raise ApprovalRefusal("APPROVAL_REQUIRED", "approval_absent")
        request = await self.request_of(tenant, lease)
        if request is None:
            raise ApprovalRefusal("APPROVAL_REQUIRED", "approval_not_verifiable")
        return await self._decided(tenant, lease, request), request

    async def _decided(
        self, tenant: str, lease: Mapping[str, Any], request: Request
    ) -> Approved:
        auto = await self._by_arbora(tenant, request)
        if auto is not None:
            return auto
        return await self._authority.verify(
            lease,
            tenant=tenant,
            proposer=request.proposer,
            gate=request.gate,
            expected=request.grant,
            now_ms=self._clock_ms(),
            consumed_at_ms=request.consumed_at_ms,
        )

    async def _by_arbora(self, tenant: str, request: Request) -> Approved | None:
        """The approval in a person's place by which this used plan ran, while it is on."""
        if self.bypass is None or request.consumed_at_ms is None:
            return None
        grant = request.grant
        return await self.bypass.approved(
            tenant, str(grant.get("plan_ref")), str(grant.get("request_digest"))
        )

    async def ran_by_itself(self, tenant: str, lease: Mapping[str, Any]) -> bool:
        """Whether arbora approved the plan of ``lease`` in a person's place."""
        plan_ref = (lease.get("grant") or {}).get("plan_ref")
        if self.bypass is None or not isinstance(plan_ref, str):
            return False
        return await self._authority.auto_of(tenant, plan_ref) is not None

    async def file(
        self,
        tenant: str,
        approval_id: str,
        grant: Mapping[str, Any],
        *,
        lifetime_ms: int,
    ) -> None:
        """File an item whose content only its filer knows, once.

        The process records the content first and then issues the item, so an item without
        that record is never approvable.
        """
        await self._expected(tenant).write(approval_id, grant)
        now_ms = self._clock_ms()
        ends = now_ms + max(1, min(lifetime_ms, MAX_EXPIRY_MS))
        answer = await self._leases.issue(
            tenant=tenant,
            lease_id=approval_id,
            kind=ACTION_APPROVAL_KIND,
            grant=dict(grant),
            issued_at_ms=now_ms,
            expires_at_ms=ends,
            hard_expires_at_ms=ends,
            idempotency_key=f"issue:{approval_id}",
        )
        if answer.get("outcome") not in {"issued", "collision"}:
            raise RuntimeError("the engine did not issue the approval item")

    async def verdict(self, tenant: str, approval_id: str) -> dict[str, Any] | None:
        """How an item ended for a waiting run, or ``None`` while it is still open.

        A closed item that does not count is a rejection with its reason. An unreadable
        directory is no answer: the run keeps waiting until its own deadline.
        """
        try:
            done, _request = await self.approved(tenant, approval_id)
        except ApprovalRefusal as refusal:
            if refusal.reason in _NO_ANSWER_YET:
                return None
            if refusal.reason == "approval_expired":
                return {"verdict": "timeout"}
            return {"verdict": "reject", "reason": refusal.reason}
        return {
            "verdict": "approve",
            "approver": done.person,
            "decided_at_ms": done.decided_at_ms,
        }

    async def missing_step(
        self, tenant: str, role: str = OPERATOR_ROLE
    ) -> dict[str, str] | None:
        """Why nobody of ``tenant`` could approve now, and the next step; else ``None``."""
        try:
            await self._authority.require_approver(tenant, (role,))
        except ApprovalRefusal as refusal:
            return refusal.details()
        return None

    async def check_open(self, tenant: str, lease: Mapping[str, Any]) -> None:
        """Refuse unless ``lease`` holds exactly the request it stands for."""
        request = await self.request_of(tenant, lease)
        refusal = grant_refusal(lease, request.grant if request else None)
        if refusal is not None:
            raise refusal

    async def record(self, lease: Mapping[str, Any], caller: Any) -> Approved:
        """Record that ``caller`` approves ``lease``; the caller then closes it."""
        return await self._judged(self._authority.record, lease, caller)

    async def refusal_for(
        self, lease: Mapping[str, Any], caller: Any
    ) -> ApprovalRefusal | None:
        """Why ``caller`` could not approve ``lease`` now, by the check of :meth:`record`."""
        try:
            await self._judged(self._authority.admit, lease, caller)
        except ApprovalRefusal as refusal:
            return refusal
        return None

    async def _judged[Answer](
        self,
        step: Callable[..., Awaitable[Answer]],
        lease: Mapping[str, Any],
        caller: Any,
    ) -> Answer:
        """``step`` of the authority for ``caller``, as a person and over their own way."""
        request = await self.request_of(caller.tenant, lease)
        if request is None:
            raise ApprovalRefusal("APPROVAL_REQUIRED", "approval_not_verifiable")
        if not acts_as_person(caller) or caller.delegated:
            raise ApprovalRefusal("APPROVAL_REQUIRED", "decider_not_a_person")
        try:
            return await step(
                lease,
                tenant=caller.tenant,
                subject=caller.principal,
                proposer=request.proposer,
                gate=request.gate,
                expected=request.grant,
                way=Way(
                    client=caller.client,
                    here=_known_here(caller),
                    mfa_at_ms=_factor_of(caller, lease, request),
                ),
                now_ms=self._clock_ms(),
            )
        except ApprovalRefusal as refusal:
            if (
                refusal.code == "APPROVAL_REQUIRED"
                and request.proposer == caller.principal
            ):
                refusal = ApprovalRefusal(
                    "SELF_APPROVAL", refusal.reason, refusal.next_step
                )
            raise _next_for(refusal, lease, caller, request) from None
