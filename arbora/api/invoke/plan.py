"""Ten-minute, single-use confirmation leases held by medulla."""

from __future__ import annotations

import json
import secrets
import time
from base64 import urlsafe_b64decode, urlsafe_b64encode
from binascii import Error as Base64Error
from collections.abc import Callable, Collection, Mapping
from dataclasses import asdict, dataclass
from enum import StrEnum
from types import MappingProxyType
from typing import Any, Protocol

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from arbora.access.approval_leases import ACTION_APPROVAL_KIND, APPROVAL_ID_PREFIX
from arbora.api.domain.finance.money_operations import MONEY_OPERATIONS
from arbora.api.invoke.approval_rules import OPERATOR_ROLE
from arbora.api.invoke.gate_class import GateResolution
from arbora.api.invoke.steps import RequestCaller
from arbora.core.claims import claim_values, params_digest
from arbora.security.operation_result import OpError

PLAN_TTL_MS = 600_000


class PlanState(StrEnum):
    ISSUED = "issued"
    CONSUMED = "consumed"
    EXECUTING = "executing"
    DONE = "done"
    FAILED = "failed"
    EXPIRED = "expired"


class PlanEvent(StrEnum):
    CONSUME = "consume"
    BEGIN = "begin"
    FINISH_OK = "finish_ok"
    FINISH_ERR = "finish_err"
    EXPIRE = "expire"


_P, _V = PlanState, PlanEvent
#: The six legal edges of the plan lease machine (ARBORA-OPS-R901). ``consume``
#: also needs the guard ``before_hard_expiry``, decided by :func:`plan_state`.
PLAN_EDGES: Mapping[tuple[PlanState, PlanEvent], PlanState] = MappingProxyType(
    {
        (_P.ISSUED, _V.CONSUME): _P.CONSUMED,
        (_P.CONSUMED, _V.BEGIN): _P.EXECUTING,
        (_P.EXECUTING, _V.FINISH_OK): _P.DONE,
        (_P.EXECUTING, _V.FINISH_ERR): _P.FAILED,
        (_P.CONSUMED, _V.FINISH_ERR): _P.FAILED,
        (_P.ISSUED, _V.EXPIRE): _P.EXPIRED,
    }
)
#: A lease is issued first; every plan reference starts here.
INITIAL = _P.ISSUED
#: Done, Failed and Expired are real ends: the confirmed call finished, the confirmed call
#: failed, or the lease lapsed unused. A spent lease is never reused; a new plan is issued.
TERMINALS = (_P.DONE, _P.FAILED, _P.EXPIRED)


@dataclass(frozen=True, slots=True)
class PlanLease:
    """The lease a confirmed call runs under: its id and the state the machine reads from it."""

    id: str
    state: PlanState


class IllegalPlanTransition(RuntimeError):
    code = "PLAN_TRANSITION_ILLEGAL"
    machine = "plan_lease"

    def __init__(self, state: PlanState, event: PlanEvent) -> None:
        super().__init__(f"{self.code}: {state} --{event}-->")
        self.from_state = state
        self.event = event


def transition(state: PlanState, event: PlanEvent) -> PlanState:
    """The one function that decides every plan lease edge."""
    target = PLAN_EDGES.get((state, event))
    if target is None:
        raise IllegalPlanTransition(state, event)
    return target


_ENGINE_STATUS = MappingProxyType(
    {
        "active": PlanState.ISSUED,
        "consumed": PlanState.CONSUMED,
        "executing": PlanState.EXECUTING,
        "done": PlanState.DONE,
        "failed": PlanState.FAILED,
    }
)


def plan_state(lease: Mapping[str, Any], now_ms: int) -> PlanState:
    """The machine state of an engine plan lease.

    An active lease at or past its hard expiry is ``Expired`` (the guard
    ``before_hard_expiry`` fails); any status the machine does not name
    (expired, revoked) reads as ``Expired`` too.
    """
    state = _ENGINE_STATUS.get(str(lease.get("status")), PlanState.EXPIRED)
    if state is PlanState.ISSUED and int(lease.get("hard_expires_at_ms", 0)) <= now_ms:
        return PlanState.EXPIRED
    return state


def approval_id_for(plan_ref: str) -> str:
    """The approval lease id of one gated plan: one item per plan."""
    return APPROVAL_ID_PREFIX + plan_ref.removeprefix("arbora_plan:")


def approval_ref_of(idempotency_key: str | None) -> str:
    """The approval reference a plan-confirmed dispatch carries to its child.

    The pipeline dispatches under the key ``plan:<plan_ref>`` only after it
    validated and consumed that plan; any other call has no approval.
    """
    key = idempotency_key or ""
    return approval_id_for(key[len("plan:") :]) if key.startswith("plan:") else ""


MAX_SEALED_PLAN_BYTES = 16_384


@dataclass(frozen=True, slots=True)
class PlanBinding:
    op_id: str
    params_digest: str
    principal: str
    tenant: str
    policy_revision: str
    registry_digest: str
    effect: str
    confirm: str

    def as_grant(self) -> dict[str, str]:
        return asdict(self)


def bind_plan(
    op: Any, params: Mapping[str, Any], caller: RequestCaller, registry_digest: str
) -> PlanBinding:
    return PlanBinding(
        op.id,
        params_digest(params),
        caller.principal,
        caller.tenant,
        caller.policy_revision,
        registry_digest,
        op.effect.value,
        op.confirm.value,
    )


class EgPlanStore:
    """Use EG's allowlisted control leases; caller supplies a service-authorized client."""

    def __init__(
        self,
        client: Any,
        *,
        lease_kind: str,
        seal_key: bytes | None = None,
        clock_ms: Callable[[], int] | None = None,
    ) -> None:
        self._clock_ms = clock_ms or (lambda: int(time.time() * 1000))
        if not isinstance(lease_kind, str) or not lease_kind:
            raise ValueError("configured plan lease kind is required")
        self._lease_kind = lease_kind
        self._leases = client.control_leases
        if seal_key is not None and len(seal_key) != 32:
            raise ValueError("plan seal key must be 32 bytes")
        self._cipher = AESGCM(seal_key) if seal_key is not None else None

    def _seal(self, plan_ref: str, params: Mapping[str, Any]) -> str:
        if self._cipher is None:
            raise RuntimeError("console plan seal key is unavailable")
        raw = json.dumps(
            claim_values(params),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        ).encode()
        if len(raw) > MAX_SEALED_PLAN_BYTES:
            raise ValueError("console plan arguments exceed the sealed limit")
        nonce = secrets.token_bytes(12)
        ciphertext = self._cipher.encrypt(nonce, raw, plan_ref.encode())
        return urlsafe_b64encode(nonce + ciphertext).decode("ascii")

    def _open(self, plan_ref: str, sealed: str) -> dict[str, Any]:
        if self._cipher is None:
            raise RuntimeError("console plan seal key is unavailable")
        raw = urlsafe_b64decode(sealed.encode("ascii"))
        if len(raw) < 29 or len(raw) > MAX_SEALED_PLAN_BYTES + 28:
            raise ValueError("invalid sealed plan size")
        decoded = self._cipher.decrypt(raw[:12], raw[12:], plan_ref.encode())
        params = json.loads(decoded)
        if not isinstance(params, dict):
            raise ValueError("sealed plan arguments are invalid")
        return params

    def expiry_ms(self, gate: GateResolution | None = None) -> int:
        """When a plan issued now ends: the gate's own window, else the default."""
        lifetime = PLAN_TTL_MS
        if gate is not None and gate.source == "engine":
            lifetime = gate.expires_in_ms
        return self._clock_ms() + lifetime

    async def issue(
        self,
        binding: PlanBinding,
        params: Mapping[str, Any] | None = None,
        gate: GateResolution | None = None,
    ) -> str:
        plan_ref = f"arbora_plan:{secrets.token_hex(24)}"
        now_ms = self._clock_ms()
        grant = binding.as_grant()
        lifetime_ms = PLAN_TTL_MS
        if gate is not None:
            grant.update(gate.as_grant())
            if gate.source == "engine":
                lifetime_ms = gate.expires_in_ms
        if binding.confirm == "console":
            if params is None or params_digest(params) != binding.params_digest:
                raise ValueError("console plan arguments do not match binding")
            grant["sealed_params"] = self._seal(plan_ref, params)
        answer = await self._leases.issue(
            tenant=binding.tenant,
            lease_id=plan_ref,
            kind=self._lease_kind,
            grant=grant,
            issued_at_ms=now_ms,
            expires_at_ms=now_ms + lifetime_ms,
            hard_expires_at_ms=now_ms + lifetime_ms,
            idempotency_key=f"issue:{plan_ref}",
        )
        if answer.get("outcome") != "issued":
            raise RuntimeError("EG did not issue arbora.plan lease")
        if gate is not None and gate.source == "engine":
            await self._file_approval(plan_ref, binding, gate, now_ms)
        return plan_ref

    async def _file_approval(
        self, plan_ref: str, binding: PlanBinding, gate: GateResolution, now_ms: int
    ) -> None:
        """File the inbox item of a gated plan as an engine approval lease."""
        approval_id = approval_id_for(plan_ref)
        expires = now_ms + gate.expires_in_ms
        answer = await self._leases.issue(
            tenant=binding.tenant,
            lease_id=approval_id,
            kind=ACTION_APPROVAL_KIND,
            grant={
                "request_digest": binding.params_digest,
                "plan_ref": plan_ref,
                "op_id": binding.op_id,
                "proposer": binding.principal,
                **gate.as_grant(),
            },
            issued_at_ms=now_ms,
            expires_at_ms=expires,
            hard_expires_at_ms=expires,
            idempotency_key=f"issue:{approval_id}",
        )
        if answer.get("outcome") != "issued":
            raise RuntimeError("EG did not issue the approval lease")

    async def get_console_plan(
        self, plan_ref: str, caller: RequestCaller, registry_digest: str
    ) -> tuple[dict[str, Any] | None, OpError | None]:
        """Read only this caller's live, sealed plan for attended review."""

        lease = await self._leases.get(tenant=caller.tenant, lease_id=plan_ref)
        refusal = _live_lease_refusal(lease, self._lease_kind, self._clock_ms())
        if refusal is not None:
            return None, refusal
        grant = lease.get("grant")
        refusal = _console_grant_refusal(grant, caller, registry_digest)
        if refusal is not None:
            return None, refusal
        return self._console_params(plan_ref, grant)

    def _console_params(
        self, plan_ref: str, grant: Mapping[str, Any]
    ) -> tuple[dict[str, Any] | None, OpError | None]:
        sealed = grant.get("sealed_params")
        if not isinstance(sealed, str):
            return None, OpError("PLAN_MISMATCH")
        try:
            params = self._open(plan_ref, sealed)
        except (ValueError, TypeError, InvalidTag, Base64Error):
            return None, OpError("PLAN_MISMATCH")
        if params_digest(params) != grant.get("params_digest"):
            return None, OpError("PLAN_MISMATCH")
        return {"plan_ref": plan_ref, "op": grant.get("op_id"), "params": params}, None

    async def validate(
        self, plan_ref: str, binding: PlanBinding, now_ms: int | None = None
    ) -> tuple[dict[str, Any] | None, OpError | None]:
        now_ms = self._clock_ms() if now_ms is None else now_ms
        lease = await self._leases.get(tenant=binding.tenant, lease_id=plan_ref)
        refusal = _live_lease_refusal(lease, self._lease_kind, now_ms)
        if refusal is not None:
            return None, refusal
        grant = lease.get("grant")
        if not isinstance(grant, Mapping):
            return None, OpError("PLAN_MISMATCH")
        if (
            grant.get("registry_digest") != binding.registry_digest
            or grant.get("policy_revision") != binding.policy_revision
        ):
            return None, OpError("PLAN_STALE")
        if any(grant.get(key) != value for key, value in binding.as_grant().items()):
            return None, OpError("PLAN_MISMATCH")
        return lease, None

    async def consume(
        self,
        plan_ref: str,
        binding: PlanBinding,
        *,
        own_confirmation: bool = False,
        confirmer_roles: Collection[str] = (),
    ) -> OpError | None:
        """Consume a confirmed plan.

        ``own_confirmation`` says the confirming caller is the person themselves: a
        human, undelegated, on the console with a fresh second factor. It stands for
        the approval of a single-approver destructive plan that is not a money plan,
        and never for anything else.
        """
        now_ms = self._clock_ms()  # one clock read per consume (R918.4)
        lease, refusal = await self.validate(plan_ref, binding, now_ms)
        if refusal is not None:
            return refusal
        assert lease is not None
        refusal = await self._approval_refusal(
            plan_ref, lease, binding, now_ms, (own_confirmation, confirmer_roles)
        )
        if refusal is not None:
            return refusal
        answer = await self._leases.transition(
            tenant=binding.tenant,
            lease_id=plan_ref,
            expected_revision=int(lease["revision"]),
            to="consumed",
            idempotency_key=f"consume:{plan_ref}",
        )
        return None if answer.get("outcome") == "applied" else OpError("PLAN_EXPIRED")

    async def lease(self, plan_ref: str, tenant: str) -> PlanLease | None:
        """The lease ``plan_ref`` names with the state the machine reads, or ``None`` when absent."""
        lease = await self._leases.get(tenant=tenant, lease_id=plan_ref)
        if not lease or lease.get("kind") != self._lease_kind:
            return None
        return PlanLease(plan_ref, plan_state(lease, self._clock_ms()))

    async def approval_pending(self, plan_ref: str, tenant: str) -> bool:
        """True while an engine-gated plan waits for an approver (retriable, not journaled)."""
        lease = await self._leases.get(tenant=tenant, lease_id=plan_ref)
        grant = lease.get("grant") if isinstance(lease, Mapping) else None
        if not isinstance(grant, Mapping) or grant.get("gate_source") != "engine":
            return False
        item = await self._leases.get(tenant=tenant, lease_id=approval_id_for(plan_ref))
        if not isinstance(item, Mapping) or item.get("status") != "active":
            return False
        deadline = min(
            int(item.get("expires_at_ms", 0) or 0),
            int(item.get("hard_expires_at_ms", 0) or 0),
        )
        return self._clock_ms() < deadline

    async def _approval_refusal(
        self,
        plan_ref: str,
        lease: Mapping[str, Any],
        binding: PlanBinding,
        now_ms: int,
        own: tuple[bool, Collection[str]] = (False, ()),
    ) -> OpError | None:
        """A plan the engine gated runs only after an approver approved its item."""
        grant = lease.get("grant")
        if not isinstance(grant, Mapping) or grant.get("gate_source") != "engine":
            return _ungated_refusal(binding)
        item = await self._leases.get(
            tenant=binding.tenant, lease_id=approval_id_for(plan_ref)
        )
        return await self._item_outcome(item, plan_ref, binding, grant, now_ms, own)

    async def _item_outcome(
        self,
        item: Any,
        plan_ref: str,
        binding: PlanBinding,
        grant: Mapping[str, Any],
        now_ms: int,
        own: tuple[bool, Collection[str]],
    ) -> OpError | None:
        """The item's refusal, unless the person's own confirmation stands for it."""
        refusal = _item_refusal(item, now_ms)
        if own[0] and _own_may_approve(binding, grant, refusal, own[1]):
            return await self._record_own_confirmation(plan_ref, binding, item)
        return _with_approvers(refusal, plan_ref, grant)

    async def _record_own_confirmation(
        self, plan_ref: str, binding: PlanBinding, item: Mapping[str, Any]
    ) -> OpError | None:
        """Close the open approval item as the person's own confirmation.

        The item moves pending to approved by compare-and-set on its revision, so it does
        not stay in the inbox and a concurrent decision on it wins or loses cleanly.
        """
        answer = await self._leases.transition(
            tenant=binding.tenant,
            lease_id=approval_id_for(plan_ref),
            expected_revision=int(item["revision"]),
            to="consumed",
            idempotency_key=f"own-confirmation:{plan_ref}",
        )
        if isinstance(answer, Mapping) and answer.get("outcome") == "applied":
            return None
        return OpError("APPROVAL_REQUIRED", {"reason": "the approval item changed"})


def _ungated_refusal(binding: PlanBinding) -> OpError | None:
    """No gate came back: only a plan that cannot lose anything or move money continues."""
    return _no_gate_refusal(binding) if _needs_approval(binding) else None


def _own_may_approve(
    binding: PlanBinding,
    grant: Mapping[str, Any],
    refusal: OpError | None,
    roles: Collection[str],
) -> bool:
    """The person's own console confirmation approves a plan still waiting for approval.

    Only a destructive plan that is not a money plan, under a single-approver gate.
    A denied or expired item is never lifted, and the person must hold one of the gate's
    approver roles: a rule that names a role is not bypassed by every console user.
    """
    named = set(_approvers("", grant)["approver_roles"])
    held = bool(set(roles) & named)
    return _pending(refusal) and held and _single_destructive(binding, grant)


def _pending(refusal: OpError | None) -> bool:
    return getattr(refusal, "code", None) == "APPROVAL_REQUIRED"


def _single_destructive(binding: PlanBinding, grant: Mapping[str, Any]) -> bool:
    """A destructive or admin plan, not money, under a single-approver gate."""
    return (
        binding.op_id not in MONEY_OPERATIONS
        and binding.effect in {"destructive", "admin"}
        and grant.get("gate_two_person") is not True
    )


def _approvers(plan_ref: str, grant: Mapping[str, Any] | None) -> dict[str, Any]:
    """Who can approve a plan and where, for a refusal that stops it."""
    roles = (grant or {}).get("approver_roles") or [OPERATOR_ROLE]
    return {
        "approver_roles": list(roles),
        "approval_id": approval_id_for(plan_ref),
        "where": "approvals.decide, or the console approvals inbox",
    }


def _with_approvers(
    refusal: OpError | None, plan_ref: str, grant: Mapping[str, Any]
) -> OpError | None:
    if refusal is None or refusal.code != "APPROVAL_REQUIRED":
        return refusal
    return OpError(refusal.code, _approvers(plan_ref, grant))


def _no_gate_refusal(binding: PlanBinding) -> OpError:
    return OpError(
        "APPROVAL_REQUIRED",
        {
            "reason": "no approval rule covers this operation",
            "approver_roles": [OPERATOR_ROLE],
            "where": "an operator adds an ApprovalRule for the operation",
            "op": binding.op_id,
        },
    )


def _item_refusal(item: Any, now_ms: int) -> OpError | None:
    """The refusal an approval item states: absent, pending, denied or expired."""
    if not isinstance(item, Mapping) or item.get("kind") != ACTION_APPROVAL_KIND:
        return OpError("APPROVAL_REQUIRED")
    status = item.get("status")
    if status == "consumed":
        return None
    if status == "revoked":
        return OpError("APPROVAL_DENIED")
    deadline = min(
        int(item.get("expires_at_ms", 0) or 0),
        int(item.get("hard_expires_at_ms", 0) or 0),
    )
    return OpError("PLAN_EXPIRED" if now_ms >= deadline else "APPROVAL_REQUIRED")


def _needs_approval(binding: PlanBinding) -> bool:
    """A plan that causes irreversible loss or moves money is never ungated."""
    return binding.effect in {"destructive", "admin"} or (
        binding.op_id in MONEY_OPERATIONS
    )


def _live_lease_refusal(lease: Any, lease_kind: str, now_ms: int) -> OpError | None:
    """Refuse a lease that is absent, foreign, inactive or past its hard expiry."""
    if not lease or lease.get("kind") != lease_kind:
        return OpError("PLAN_MISMATCH")
    state = plan_state(lease, now_ms)
    try:
        transition(state, PlanEvent.CONSUME)
    except IllegalPlanTransition:
        return OpError(
            "PLAN_EXPIRED" if state is PlanState.EXPIRED else "PLAN_CONSUMED"
        )
    return None


def _console_grant_refusal(
    grant: Any, caller: RequestCaller, registry_digest: str
) -> OpError | None:
    if not isinstance(grant, Mapping) or grant.get("confirm") != "console":
        return OpError("PLAN_MISMATCH")
    if (
        grant.get("principal") != caller.principal
        or grant.get("tenant") != caller.tenant
    ):
        return OpError("PLAN_MISMATCH")
    if (
        grant.get("policy_revision") != caller.policy_revision
        or grant.get("registry_digest") != registry_digest
    ):
        return OpError("PLAN_STALE")
    return None


class PlanStore(Protocol):
    """Durable lease authority required by the composition root."""

    async def issue(
        self,
        binding: PlanBinding,
        params: Mapping[str, Any],
        gate: GateResolution | None = None,
    ) -> str: ...

    async def validate(
        self, plan_ref: str, binding: PlanBinding
    ) -> tuple[Mapping[str, Any] | None, OpError | None]: ...

    async def consume(
        self,
        plan_ref: str,
        binding: PlanBinding,
        *,
        own_confirmation: bool = False,
        confirmer_roles: Collection[str] = (),
    ) -> OpError | None: ...

    async def lease(self, plan_ref: str, tenant: str) -> PlanLease | None: ...
