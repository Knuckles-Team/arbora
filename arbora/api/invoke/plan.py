"""Ten-minute, single-use confirmation leases held by medulla."""

from __future__ import annotations

import json
import logging
import secrets
import time
from base64 import urlsafe_b64decode, urlsafe_b64encode
from binascii import Error as Base64Error
from collections.abc import Awaitable, Callable, Collection, Mapping
from dataclasses import asdict, dataclass, replace
from enum import StrEnum
from functools import partial
from types import MappingProxyType
from typing import Any, Protocol, cast

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from arbora.access.approval_decision import (
    ApprovalAuthority,
    ApprovalRefusal,
    Approved,
    Gate,
    Way,
    lease_refusal,
)
from arbora.access.approval_leases import ACTION_APPROVAL_KIND, APPROVAL_ID_PREFIX
from arbora.access.asking_run import RUN_ENDED, RUN_UNFINISHED, run_did_not_finish
from arbora.access.bypass_judgement import Act, bypass_covers
from arbora.access.shown_arguments import shown_plan_arguments
from arbora.api.error_texts import CONNECTOR_CHANGED, CONNECTOR_UNREAD, TOOL_CHANGED
from arbora.api.invoke.action_class import shown_class
from arbora.api.invoke.approval_rules import OPERATOR_ROLE
from arbora.api.invoke.attempts import key_of_attempt, lost_plan
from arbora.api.invoke.gate_class import (
    ALLOWED_BY_THE_HOST,
    ASKING_SOURCES,
    GateResolution,
)
from arbora.api.invoke.inner_calls import (
    InnerPlan,
    inner_definition,
    inner_effect_of,
    inner_text,
    is_payment,
    leads_to_payment,
    needs_a_person,
    shown_calls,
)
from arbora.api.invoke.open_calls import Earlier, OpenCalls
from arbora.api.invoke.personal_acts import is_own_act
from arbora.api.invoke.run_questions import RunQuestions
from arbora.api.invoke.steps import RequestCaller
from arbora.api.registry import OwnThing
from arbora.core.call_texts import beside_the_loop
from arbora.core.claims import claim_values, params_digest
from arbora.core.connector_calls import bound_release, same_tool
from arbora.run_origin import AGENT_RUN, asked_over, current_run_id
from arbora.security.anonymous import how_to_decide, page_port
from arbora.security.operation_result import OpError
from arbora.security.proposer import UNKNOWN, proposer_of
from arbora.security.run_tool_subset import asking_agent, asking_run_item

logger = logging.getLogger(__name__)

PLAN_TTL_MS = 600_000


class PlanState(StrEnum):
    ISSUED = "issued"
    CONSUMED = "consumed"
    EXECUTING = "executing"
    DONE = "done"
    FAILED = "failed"
    EXPIRED = "expired"
    #: The call was begun, and nobody knows how it ended.
    UNKNOWN = "unknown"


class PlanEvent(StrEnum):
    CONSUME = "consume"
    BEGIN = "begin"
    FINISH_OK = "finish_ok"
    FINISH_ERR = "finish_err"
    EXPIRE = "expire"
    #: The process that made the call is gone, or it left no record of it.
    LOSE = "lose"


_P, _V = PlanState, PlanEvent
#: The legal edges of the plan lease machine (ARBORA-OPS-R901, R901.1). ``consume``
#: also needs the guard ``before_hard_expiry``, decided by :func:`plan_state`.
PLAN_EDGES: Mapping[tuple[PlanState, PlanEvent], PlanState] = MappingProxyType(
    {
        (_P.ISSUED, _V.CONSUME): _P.CONSUMED,
        (_P.CONSUMED, _V.BEGIN): _P.EXECUTING,
        (_P.EXECUTING, _V.FINISH_OK): _P.DONE,
        (_P.EXECUTING, _V.FINISH_ERR): _P.FAILED,
        (_P.CONSUMED, _V.FINISH_ERR): _P.FAILED,
        (_P.ISSUED, _V.EXPIRE): _P.EXPIRED,
        (_P.CONSUMED, _V.LOSE): _P.UNKNOWN,
        (_P.EXECUTING, _V.LOSE): _P.UNKNOWN,
        # The journal may still learn how it ended.
        (_P.UNKNOWN, _V.FINISH_OK): _P.DONE,
        (_P.UNKNOWN, _V.FINISH_ERR): _P.FAILED,
    }
)
#: A lease is issued first; every plan reference starts here.
INITIAL = _P.ISSUED
#: The kind of the engine lease that holds a plan.
PLAN_LEASE_KIND = "arbora.plan"
#: Done, Failed and Expired are real ends: the confirmed call finished, the confirmed call
#: failed, or the lease lapsed unused. A spent lease is never reused; a new plan is issued.
TERMINALS = (_P.DONE, _P.FAILED, _P.EXPIRED)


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


#: The engine knows only whether the lease was used; how the call ended is in the effect
#: journal (``plan_outcome``).
_ENGINE_STATUS = MappingProxyType(
    {
        "active": PlanState.ISSUED,
        "consumed": PlanState.CONSUMED,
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
#: What a plan lease holds beside its binding and its gate.
_SEALED = "sealed_params"
#: Why a stored plan can not be opened: the key that sealed it was replaced.
SEALED_BY_ANOTHER = "arbora has another key since this preview; preview the call again"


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
    #: ``human``, ``service`` or ``unknown``, from the verified session.
    principal_kind: str = UNKNOWN
    #: The arguments as text for the person who approves, secret values masked.
    arguments: str = ""
    #: The inner call that this plan covers, or empty (ARBORA-OPS-R918.20).
    inner: str = ""
    #: How the request came: an agent run or a client (ARBORA-OPS-R918.27).
    asked_over: str = ""
    #: ``yes`` when only a person approves the called tool (ARBORA-OPS-R918.29).
    only_a_person: str = ""
    #: The WorkItem of the run that asked, or empty (ARBORA-OPS-R918.35).
    asked_by_run: str = ""
    #: The digest of the called tool's definition, or empty (ARBORA-OPS-R918.54).
    definition: str = ""
    #: ``yes`` when the called tool pays (ARBORA-OPS-R918.72).
    pays: str = ""
    #: The port of the page of the arbora that asked, without sign-in only
    #: (ARBORA-IDENTITY-R004.6.2).
    asked_at: str = ""
    #: Which agent asked, for which step of which run; empty outside of a run
    #: (ARBORA-A2A-R043.1).
    asked_as: str = ""
    #: The arguments that the called tool declares secret, as a JSON list, or empty when it
    #: says nothing (ARBORA-OPS-R918.12.4).
    declared_secrets: str = ""
    #: Why the called tool has a question of its own (ARBORA-OPS-R867.24).
    asked_because: str = ""
    #: How its person confirms the removal of their own thing, or empty
    #: (ARBORA-OPS-R918.81).
    own_thing: str = ""

    def as_issued(self, grant: Mapping[str, Any]) -> PlanBinding:
        """This binding with the way in which the plan of ``grant`` was asked for."""
        return replace(
            self,
            asked_over=str(grant.get("asked_over") or ""),
            asked_by_run=str(grant.get("asked_by_run", "")),
            asked_at=str(grant.get("asked_at", "")),
            asked_as=str(grant.get("asked_as", "")),
            asked_because=str(grant.get("asked_because", "")),
        )

    def as_grant(self) -> dict[str, str]:
        return asdict(self)


class PersonStanding(StrEnum):
    """What a person's own confirmation may stand for."""

    #: On the console, with a fresh second factor.
    CONSOLE = "console"
    #: The one person of an installation without sign-in, on arbora's own page
    #: (ARBORA-IDENTITY-R004.6).
    LOCAL = "local"
    #: A program with the local secret, or one that the person started over stdio. It can
    #: be an agent, so it confirms only a write that no rule asks a person about.
    PROGRAM = "program"
    #: Signed in, in a program in which people write themselves. It answers what a run of theirs asked for in an
    #: ordinary write, and nothing else (ARBORA-OPS-R867.14).
    SESSION = "session"


@dataclass(frozen=True, slots=True)
class ConfirmingPerson:
    """The person who confirms their own plan on the console, and their own session."""

    roles: frozenset[str]
    mfa_at_ms: int
    #: Moves a control lease AS THIS PERSON, so the engine records them as the decider.
    transition: Callable[..., Awaitable[Any]]
    standing: PersonStanding
    #: When the provider proved a second factor in this session, or ``None``.
    second_factor_at_ms: int | None = None


def approval_grant(
    plan_ref: str, binding: PlanBinding, gate: GateResolution
) -> dict[str, Any]:
    """The whole content of the approval item of one gated plan."""
    return {
        "request_digest": binding.params_digest,
        "plan_ref": plan_ref,
        "op_id": binding.op_id,
        "proposer": binding.principal,
        "proposer_kind": binding.principal_kind,
        "asked_over": binding.asked_over,
        "asked_by_run": binding.asked_by_run,
        "asked_at": binding.asked_at,
        "asked_as": binding.asked_as,
        "asked_because": binding.asked_because,
        "arguments": binding.arguments,
        "pays": _yes(is_payment(binding.as_grant())),
        "declared_secrets": binding.declared_secrets,
        **gate.as_grant(),
    }


def deciding_gate(binding: PlanBinding, gate: GateResolution) -> Gate:
    """Who may approve the plan of ``binding`` under ``gate``."""
    return Gate(
        frozenset(gate.approver_roles),
        two_person=gate.two_person,
        money=is_payment(binding.as_grant()),
    )


def _proposer_kind(caller: RequestCaller) -> str:
    """The kind of the proposer; a caller that is not its session's principal is unknown."""
    principal, kind = proposer_of(caller.session)
    return kind if principal == caller.principal else UNKNOWN


def _shown(op: Any, params: Mapping[str, Any], inner: InnerPlan | None) -> str:
    """What the approver reads: the arguments, and first the call that they lead to."""
    text = shown_plan_arguments(
        op.id,
        params,
        op.secret_arguments,
        op.fixed_values,
        plain=op.plain_arguments,
        pays=leads_to_payment(op, inner),
    )
    calls = shown_calls(inner)
    if not calls:
        return text
    rest = {k: v for k, v in json.loads(text).items() if k not in calls}
    return json.dumps({**calls, **rest}, ensure_ascii=False)


def _yes(answer: bool) -> str:
    return "yes" if answer else ""


def _named(own: OwnThing | None) -> str:
    return "" if own is None else own.value


def _declared(paths: Collection[str] | None) -> str:
    return "" if paths is None else json.dumps(sorted(paths))


def bind_plan(
    op: Any,
    params: Mapping[str, Any],
    caller: RequestCaller,
    registry_digest: str,
    inner: InnerPlan | None = None,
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
        _proposer_kind(caller),
        _shown(op, params, inner),
        inner_text(inner),
        asked_over(caller.session),
        _yes(op.only_a_person),
        asking_run_item(),
        op.definition,
        _yes(op.pays),
        page_port(),
        asking_agent(),
        _declared(op.secret_arguments),
        op.asked_because,
        _named(op.own_thing),
    )


async def bound_plan(
    op: Any,
    params: Mapping[str, Any],
    caller: RequestCaller,
    registry_digest: str,
    inner: InnerPlan | None = None,
) -> PlanBinding:
    """The same, without holding up other callers while long arguments are read."""
    return await beside_the_loop(
        params, partial(bind_plan, op, params, caller, registry_digest, inner)
    )


def _another_tool(grant: Mapping[str, Any], binding: PlanBinding) -> str:
    """What changed about the called tool, or about that of the inner call, since the plan."""
    now = (binding.definition, inner_definition(binding.inner))
    issued = _issued_tools(grant)
    return "" if issued == now else _change_of(issued, now)


def _issued_tools(grant: Mapping[str, Any]) -> tuple[str, str]:
    inner = str(grant.get("inner") or "")
    return str(grant.get("definition") or ""), inner_definition(inner)


def _change_of(issued: tuple[str, str], now: tuple[str, str]) -> str:
    if not all(map(same_tool, issued, now)):
        return TOOL_CHANGED
    unread = any(map(_release_unread, issued, now))
    return CONNECTOR_UNREAD if unread else CONNECTOR_CHANGED


def _release_unread(issued: str, now: str) -> bool:
    return bool(bound_release(issued)) and not bound_release(now)


def _stale(grant: Mapping[str, Any], binding: PlanBinding) -> OpError | None:
    """Why the plan no longer fits the operations, the policy or the called tool."""
    if (
        grant.get("registry_digest") != binding.registry_digest
        or grant.get("policy_revision") != binding.policy_revision
    ):
        return OpError("PLAN_STALE")
    if changed := _another_tool(grant, binding):
        return OpError("PLAN_STALE", {"reason": changed})
    return None


def _recorded_arguments(grant: Mapping[str, Any]) -> Any:
    return json.loads(str(grant.get("arguments") or "{}"))


class ExpectedContent(Protocol):
    """The process's own record of what each approval item asks for."""

    async def write(self, lease_id: str, grant: Mapping[str, Any]) -> None: ...


class AutoApproval(Protocol):
    """Approves in the place of one person, and says whether it did."""

    async def approve(
        self,
        session: Any,
        ref: str,
        facts: Mapping[str, Any],
        *,
        asked_at_ms: int,
    ) -> bool: ...

    async def covers(self, session: Any, asked_at_ms: int) -> bool: ...

    async def approved(self, tenant: str, ref: str, digest: str) -> Approved | None: ...


class _NoBypass:
    """The default: arbora approves nothing."""

    async def covers(self, _session: Any, _asked_at_ms: int) -> bool:
        return False

    async def approve(self, *_args: Any, **_options: Any) -> bool:
        return False

    async def approved(self, *_args: Any) -> None:
        return None


NO_BYPASS: AutoApproval = _NoBypass()


class EgPlanStore:
    """Use EG's allowlisted control leases; caller supplies a service-authorized client."""

    def __init__(
        self,
        client: Any,
        *,
        lease_kind: str,
        seal_key: bytes | None = None,
        clock_ms: Callable[[], int] | None = None,
        authority: ApprovalAuthority | None = None,
        expected: Callable[[str], ExpectedContent] | None = None,
        bypass: AutoApproval = NO_BYPASS,
        open_calls: OpenCalls | None = None,
    ) -> None:
        #: Approves in the place of a person who switched that on (R918.29).
        self._bypass = bypass
        #: Where the process keeps what each item asks for; an item that is not in it is
        #: never approvable.
        self._expected = expected
        #: Says whether an approval counts; without one no gated plan runs.
        self._authority = authority
        self._clock_ms = clock_ms or (lambda: int(time.time() * 1000))
        if not isinstance(lease_kind, str) or not lease_kind:
            raise ValueError("configured plan lease kind is required")
        self._lease_kind = lease_kind
        self._leases = client.control_leases
        self._questions = RunQuestions(self._leases, seal_key)
        #: The engine's record of the runs, as arbora's process reads it.
        self._runs = getattr(client, "work_items", None)
        #: Which calls have no answer; without it the bypass approves nothing.
        self._open_calls = open_calls
        if seal_key is not None and len(seal_key) != 32:
            raise ValueError("plan seal key must be 32 bytes")
        self._cipher = AESGCM(seal_key) if seal_key is not None else None

    @property
    def leases(self) -> Any:
        """The engine's leases, for a reader of what became of a plan."""
        return self._leases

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

    def _sealed(
        self,
        plan_ref: str,
        binding: PlanBinding,
        params: Mapping[str, Any] | None,
        gate: GateResolution | None,
    ) -> dict[str, str]:
        """The sealed arguments of a plan that is sent later without them."""
        same = params is not None and params_digest(params) == binding.params_digest
        if binding.confirm == "console":
            if params is None or not same:
                raise ValueError("console plan arguments do not match binding")
            return {_SEALED: self._seal(plan_ref, params)}
        asks = gate is not None and gate.asks
        if params is None or not (same and asks and binding.asked_by_run):
            return {}
        return self._sealed_if_it_can_be(plan_ref, params)

    def _sealed_if_it_can_be(
        self, plan_ref: str, params: Mapping[str, Any]
    ) -> dict[str, str]:
        """Without a key, or when they are too large, the sender gives them again."""
        if self._cipher is None:
            return {}
        try:
            return {_SEALED: self._seal(plan_ref, params)}
        except ValueError:
            return {}

    async def own_arguments(
        self, plan_ref: str, caller: RequestCaller, op_id: str
    ) -> dict[str, Any] | OpError | None:
        """The arguments of the caller's own plan for a question of a run.

        ``None`` when the plan keeps none or is not this caller's plan of ``op_id``.
        """
        grant = await self.grant_of(plan_ref, caller.tenant)
        whose = (grant.get("principal"), grant.get("tenant"), grant.get("op_id"))
        sealed = grant.get(_SEALED)
        if whose != (caller.principal, caller.tenant, op_id):
            return None
        if not grant.get("asked_by_run") or not isinstance(sealed, str):
            return None
        try:
            return self._open(plan_ref, sealed)
        except (ValueError, TypeError, InvalidTag, Base64Error) as exc:
            return _unopened(exc)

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
        if gate is not None and gate.asks:
            lifetime = gate.expires_in_ms
        return self._clock_ms() + lifetime

    async def issue(
        self,
        binding: PlanBinding,
        params: Mapping[str, Any] | None = None,
        gate: GateResolution | None = None,
    ) -> str:
        now_ms = self._clock_ms()
        plan_ref, is_open = await self._place(binding, gate, now_ms)
        if not is_open:
            await self._issue(plan_ref, binding, params, gate, now_ms)
        return plan_ref

    async def _issue(
        self,
        plan_ref: str,
        binding: PlanBinding,
        params: Mapping[str, Any] | None,
        gate: GateResolution | None,
        now_ms: int,
    ) -> None:
        grant = binding.as_grant()
        lifetime_ms = PLAN_TTL_MS
        if gate is not None:
            grant.update(gate.as_grant())
            if gate.asks:
                lifetime_ms = gate.expires_in_ms
        grant.update(self._sealed(plan_ref, binding, params, gate))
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
        if gate is not None and gate.asks:
            await self._file_approval(plan_ref, binding, gate, now_ms)

    async def _place(
        self, binding: PlanBinding, gate: GateResolution | None, now_ms: int
    ) -> tuple[str, bool]:
        """The reference of a plan, and whether the run that asks has it open already."""
        if not binding.asked_by_run or gate is None or not gate.asks:
            return f"arbora_plan:{secrets.token_hex(24)}", False
        return await self._questions.place(
            binding.tenant,
            binding.asked_by_run,
            {**binding.as_grant(), **gate.as_grant()},
            approval_id_for,
            now_ms,
        )

    async def grant_of(self, plan_ref: str, tenant: str) -> Mapping[str, Any]:
        """What the plan was made under; empty when it is no plan of this store."""
        lease = await self._leases.get(tenant=tenant, lease_id=plan_ref)
        if not isinstance(lease, Mapping) or lease.get("kind") != self._lease_kind:
            return {}
        return cast("Mapping[str, Any]", lease.get("grant") or {})

    async def _file_approval(
        self, plan_ref: str, binding: PlanBinding, gate: GateResolution, now_ms: int
    ) -> None:
        """File the inbox item of a gated plan as an engine approval lease.

        The process records the content first, from the verified caller. Who else can
        issue a lease can not write that record, so their item asks for nothing.
        """
        approval_id = approval_id_for(plan_ref)
        content = approval_grant(plan_ref, binding, gate)
        await self._record_content(binding.tenant, approval_id, content)
        expires = now_ms + gate.expires_in_ms
        answer = await self._leases.issue(
            tenant=binding.tenant,
            lease_id=approval_id,
            kind=ACTION_APPROVAL_KIND,
            grant=content,
            issued_at_ms=now_ms,
            expires_at_ms=expires,
            hard_expires_at_ms=expires,
            idempotency_key=f"issue:{approval_id}",
        )
        if answer.get("outcome") != "issued":
            raise RuntimeError("EG did not issue the approval lease")

    async def _record_content(
        self, tenant: str, approval_id: str, content: Mapping[str, Any]
    ) -> None:
        if self._expected is not None:
            await self._expected(tenant).write(approval_id, content)

    async def get_console_plan(
        self, plan_ref: str, caller: RequestCaller, registry_digest: str
    ) -> tuple[dict[str, Any] | None, OpError | None]:
        """Read only this caller's live, sealed plan for attended review."""

        lease = await self._leases.get(tenant=caller.tenant, lease_id=plan_ref)
        refusal = _live_lease_refusal(lease, self._lease_kind, self._clock_ms())
        if refusal is not None:
            return None, refusal
        grant = lease.get("grant")
        refusal = await self._console_refusal(grant, caller, registry_digest)
        if refusal is not None:
            return None, refusal
        return self._console_params(plan_ref, grant)

    async def held_call(
        self, plan_ref: str, caller: RequestCaller, registry_digest: str
    ) -> tuple[str, dict[str, Any]] | OpError:
        """The operation and the arguments of this caller's own held plan."""
        shown, refusal = await self.get_console_plan(plan_ref, caller, registry_digest)
        if shown is None:
            return refusal or OpError("PLAN_MISMATCH")
        lease = await self._leases.get(tenant=caller.tenant, lease_id=plan_ref)
        params = self._open(plan_ref, str(lease["grant"][_SEALED]))
        return str(shown["op"]), params

    async def _run_refusal(
        self, tenant: str, grant: Mapping[str, Any]
    ) -> OpError | None:
        """A plan that a run asked for lives no longer than a run that did not finish."""
        now_ms = self._clock_ms()
        if await run_did_not_finish(self._runs, tenant, grant, now_ms):
            return OpError(
                "PLAN_EXPIRED", {"reason": RUN_UNFINISHED, "next_step": RUN_ENDED}
            )
        return None

    async def _console_refusal(
        self, grant: Any, caller: Any, registry_digest: str
    ) -> OpError | None:
        refusal = _console_grant_refusal(grant, caller, registry_digest)
        return refusal or await self._run_refusal(caller.tenant, grant)

    async def _while_its_run_stands(
        self, tenant: str, lease: dict[str, Any], grant: Mapping[str, Any]
    ) -> tuple[dict[str, Any] | None, OpError | None]:
        refusal = await self._run_refusal(tenant, grant)
        return (lease, None) if refusal is None else (None, refusal)

    def _console_params(
        self, plan_ref: str, grant: Mapping[str, Any]
    ) -> tuple[dict[str, Any] | None, OpError | None]:
        sealed = grant.get("sealed_params")
        if not isinstance(sealed, str):
            return None, OpError("PLAN_MISMATCH")
        try:
            params = self._open(plan_ref, sealed)
        except (ValueError, TypeError, InvalidTag, Base64Error) as exc:
            return None, _unopened(exc)
        if params_digest(params) != grant.get("params_digest"):
            return None, OpError("PLAN_MISMATCH")
        return {
            "plan_ref": plan_ref,
            "op": grant.get("op_id"),
            # What the plan recorded for its approver; the sealed values stay sealed.
            "params": _recorded_arguments(grant),
        }, None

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
        if (stale := _stale(grant, binding)) is not None:
            return None, stale
        # A person may confirm in another client than the one that asked.
        wanted = binding.as_issued(grant).as_grant()
        if any(grant.get(key) != value for key, value in wanted.items()):
            return None, OpError("PLAN_MISMATCH")
        return await self._while_its_run_stands(binding.tenant, lease, grant)

    async def confirm_own(
        self,
        plan_ref: str,
        binding: PlanBinding,
        gate: GateResolution,
        person: ConfirmingPerson,
        *,
        session: Any = None,
    ) -> OpError | None:
        """Count the person's own confirmation as the approval that a live plan waits for.

        It runs before the plan is used and before anything is journaled, so a refusal
        leaves the plan open for another approver. A plan that is not live, or not this
        one, is judged where it is used. A plan that the bypass of ``session`` answers does
        not wait for the page either (R918.29).
        """
        lease, refusal = await self.validate(plan_ref, binding)
        if lease is None or refusal is not None or not gate.asks:
            return None
        grant = lease["grant"]
        issued = binding.as_issued(grant)
        refusal = await self._gated_refusal(grant, plan_ref, issued, gate, person)
        return await self._unless_covered(refusal, lease, session)

    async def _unless_covered(
        self, refusal: OpError | None, lease: Mapping[str, Any], session: Any
    ) -> OpError | None:
        """``refusal``, unless the plan only waits and the bypass answers for the person."""
        if refusal is None or refusal.details.get("reason") not in _WAITS:
            return refusal
        answered = await self._earlier(session, lease) in _NO_LOOK_NEEDED
        return None if answered else refusal

    async def consume(
        self,
        plan_ref: str,
        binding: PlanBinding,
        *,
        gate: GateResolution | None = None,
        person: ConfirmingPerson | None = None,
        session: Any = None,
        gate_unreadable: bool = False,
    ) -> OpError | None:
        """Consume a confirmed plan.

        ``gate`` is the operation's gate as the engine answers it now; the one stored on
        the lease is only compared with it. ``person`` is set when the confirming caller is
        the person themselves: a human, undelegated, on the console with a fresh second
        factor. They may stand for the approval of their own plan only as the sole
        approver (R918.12), and never for a money plan. ``session`` is the verified session
        of the caller: for the person who switched it on, arbora approves by itself
        (R918.29). ``gate_unreadable`` says that no rule could be read.
        """
        now_ms = self._clock_ms()  # one clock read per consume (R918.4)
        lease, refusal = await self.validate(plan_ref, binding, now_ms)
        if refusal is not None:
            return refusal
        assert lease is not None
        binding = binding.as_issued(lease["grant"])
        refusal = _unreadable_gate(gate_unreadable) or await self._gated_refusal(
            lease["grant"], plan_ref, binding, gate, person
        )
        auto = refusal is not None
        refusal = await self._still_runs(
            await self._unless_auto_approved(refusal, lease, binding, session),
            lease,
            session,
        ) or await self._used(plan_ref, binding, lease)
        await self._close_answered(refusal, plan_ref, binding, gate, person)
        await self._close_calls(refusal, lease, gate, auto)
        return refusal

    async def _close_calls(
        self,
        refusal: OpError | None,
        lease: Mapping[str, Any],
        gate: GateResolution | None,
        auto: bool,
    ) -> None:
        """The person who approved this call looked at the ones that brought no answer."""
        if refusal is not None or auto or self._open_calls is None:
            return
        if gate is not None and gate.asks:
            await self._open_calls.close(lease["grant"], self._clock_ms())

    async def _close_answered(
        self,
        refusal: OpError | None,
        plan_ref: str,
        binding: PlanBinding,
        gate: GateResolution | None,
        person: ConfirmingPerson | None,
    ) -> None:
        """Take the question out of the inbox after the person of the run answered it."""
        if refusal is not None or not _answers_run(binding, gate, person):
            return
        try:
            item = await self._item(plan_ref, binding)
            await self._leases.transition(
                tenant=binding.tenant,
                lease_id=approval_id_for(plan_ref),
                expected_revision=int(item["revision"]),
                to="consumed",
                idempotency_key=key_of_attempt("answered", plan_ref),
            )
        except Exception:
            # The plan is used, so the item can start nothing; it ends by its expiry.
            logger.warning("an answered question stays listed", exc_info=True)

    async def _used(
        self, plan_ref: str, binding: PlanBinding, lease: Mapping[str, Any]
    ) -> OpError | None:
        """Mark the plan as used; of all attempts the engine lets one do it."""
        answer = await self._leases.transition(
            tenant=binding.tenant,
            lease_id=plan_ref,
            expected_revision=int(lease["revision"]),
            to="consumed",
            idempotency_key=key_of_attempt("consume", plan_ref),
        )
        applied = answer.get("outcome") == "applied"
        return None if applied else lost_plan(answer.get("lease"))

    async def _covered(self, session: Any, plan: Mapping[str, Any]) -> bool:
        """Whether arbora may approve ``plan`` in the place of the person of ``session``."""
        return await self._earlier(session, plan) is Earlier.NONE

    async def _earlier(self, session: Any, plan: Mapping[str, Any]) -> Earlier | None:
        """What earlier calls say about a plan that the bypass covers; else ``None``."""
        if self._open_calls is None or _only_a_person(plan["grant"]):
            return None
        if not await self._bypass.covers(session, _asked_at(plan)):
            return None
        return await self._open_calls.earlier(plan, self._clock_ms())

    async def _still_runs(
        self, refusal: OpError | None, lease: Mapping[str, Any], session: Any
    ) -> OpError | None:
        """``refusal``, or that an earlier call of the same tool is not over."""
        if refusal is None or refusal.details.get("reason") not in _WAITS:
            return refusal
        return _still_running(await self._earlier(session, lease)) or refusal

    async def _may_stand_in(self, session: Any, plan: Mapping[str, Any]) -> bool:
        earlier = await self._earlier(session, plan)
        if earlier is Earlier.RUNNING:
            raise ApprovalRefusal("APPROVAL_REQUIRED", EARLIER_CALL_RUNS, _TRY_LATER)
        return earlier is Earlier.NONE

    async def _unless_auto_approved(
        self,
        refusal: OpError | None,
        lease: Mapping[str, Any],
        binding: PlanBinding,
        session: Any,
    ) -> OpError | None:
        """``refusal``, unless the plan only waits for a person whom arbora stands in for."""
        rule = None if refusal is None else _WAITS.get(refusal.details.get("reason"))
        if rule is None or not await self._covered(session, lease):
            return refusal
        facts = {
            "op": binding.op_id,
            "request_digest": binding.params_digest,
            "arguments": binding.arguments,
            "rule": rule,
            "run": current_run_id(),
        }
        recorded = await self._bypass.approve(
            session, str(lease["lease_id"]), facts, asked_at_ms=_asked_at(lease)
        )
        return None if recorded else refusal

    async def approval_wait(
        self, plan_ref: str, tenant: str, principal: str, session: Any = None
    ) -> dict[str, Any] | None:
        """What a plan that still waits for a person tells its caller, else ``None``.

        A plan that arbora approves for ``session`` does not wait (R918.29). Only the
        principal the plan was shown to learns the approval's id and roles.
        """
        lease = await self._leases.get(tenant=tenant, lease_id=plan_ref)
        grant = lease.get("grant") if isinstance(lease, Mapping) else None
        if (
            not isinstance(grant, Mapping)
            or grant.get("gate_source") not in ASKING_SOURCES
        ):
            return None
        item = await self._leases.get(tenant=tenant, lease_id=approval_id_for(plan_ref))
        if not _open(item, self._clock_ms()):
            return None
        earlier = await self._earlier(session, lease)
        if earlier is Earlier.NONE:
            return None
        if grant["principal"] != principal:
            return {}
        return {
            **_wait_details(grant, plan_ref),
            **_BECAUSE_OF.get(earlier, {}),
        }

    async def _gated_refusal(
        self,
        grant: Mapping[str, Any],
        plan_ref: str,
        binding: PlanBinding,
        gate: GateResolution | None,
        person: ConfirmingPerson | None,
    ) -> OpError | None:
        """Why the gate of now does not let the plan run, or ``None``."""
        refusal = gate_refusal(grant, binding, gate)
        if refusal is None and gate is not None and gate.asks:
            asked = gate.for_question(grant)
            return await self._approval_refusal(plan_ref, binding, asked, person)
        return refusal

    async def _approval_refusal(
        self,
        plan_ref: str,
        binding: PlanBinding,
        gate: GateResolution,
        person: ConfirmingPerson | None,
    ) -> OpError | None:
        """A plan the engine gated runs only when a person's approval of it counts."""
        try:
            await self._decided(plan_ref, binding, gate, person)
        except ApprovalRefusal as refused:
            return _with_page(_with_approvers(refused, plan_ref, gate), person)
        return None

    async def _decided(
        self,
        plan_ref: str,
        binding: PlanBinding,
        gate: GateResolution,
        person: ConfirmingPerson | None,
    ) -> None:
        """Raise unless the run's person or an approver said yes to this plan."""
        if not await self._answered(plan_ref, binding, gate, person):
            await self._verify_approval(plan_ref, binding, gate, person)

    async def _answered(
        self,
        plan_ref: str,
        binding: PlanBinding,
        gate: GateResolution,
        person: ConfirmingPerson | None,
    ) -> bool:
        """Whether the person of the run says yes to its open question right now."""
        if not _answers_run(binding, gate, person):
            return False
        return _open(await self._item(plan_ref, binding), self._clock_ms())

    async def _verify_approval(
        self,
        plan_ref: str,
        binding: PlanBinding,
        gate: GateResolution,
        person: ConfirmingPerson | None,
    ) -> None:
        """Raise :class:`ApprovalRefusal` unless a person's approval counts now."""
        if self._authority is None:
            raise _no_authority()
        item = await self._item(plan_ref, binding)
        if person is not None and _own_may_approve(binding, gate, item, person):
            item = await self._confirm_own(plan_ref, binding, gate, item, person)
        await self._authority.verify(
            item,
            tenant=binding.tenant,
            proposer=binding.principal,
            gate=deciding_gate(binding, gate),
            expected=approval_grant(plan_ref, binding, gate),
            now_ms=self._clock_ms(),
        )

    async def approval_of(
        self,
        plan_ref: str,
        binding: PlanBinding,
        gate: GateResolution,
        session: Any = None,
    ) -> Approved:
        """The person who approved a consumed plan, judged now (R918.15).

        Raises:
            ApprovalRefusal: nobody's approval of this plan counts.
        """
        plan = await self._leases.get(tenant=binding.tenant, lease_id=plan_ref)
        auto = await self._stood_in(plan, binding, gate, session)
        return auto or await self._approval_of(plan, plan_ref, binding, gate)

    async def _stood_in(
        self, plan: Any, binding: PlanBinding, gate: GateResolution, session: Any
    ) -> Approved | None:
        """Arbora's own approval of the used plan, by the switch and the rule of now.

        ``session`` is the caller's: the connector believes what arbora says of the
        person, so who asks, for whom and through what is judged here again.
        """
        _used_at(plan)
        if gate.two_person or not await self._may_stand_in(session, plan):
            return None
        return await self._bypass.approved(
            binding.tenant, str(plan["lease_id"]), binding.params_digest
        )

    async def _approval_of(
        self,
        plan: Any,
        plan_ref: str,
        binding: PlanBinding,
        gate: GateResolution,
    ) -> Approved:
        if self._authority is None or not gate.asks:
            raise (
                _no_authority()
                if self._authority is None
                else ApprovalRefusal("APPROVAL_REQUIRED", "approval_absent")
            )
        used_at_ms = _used_at(plan)
        binding = binding.as_issued(plan["grant"])
        gate = gate.for_question(plan["grant"])
        return await self._authority.verify(
            await self._item(plan_ref, binding),
            tenant=binding.tenant,
            proposer=binding.principal,
            gate=deciding_gate(binding, gate),
            expected=approval_grant(plan_ref, binding, gate),
            now_ms=self._clock_ms(),
            consumed_at_ms=used_at_ms,
        )

    async def _item(self, plan_ref: str, binding: PlanBinding) -> Any:
        return await self._leases.get(
            tenant=binding.tenant, lease_id=approval_id_for(plan_ref)
        )

    async def _confirm_own(
        self,
        plan_ref: str,
        binding: PlanBinding,
        gate: GateResolution,
        item: Mapping[str, Any],
        person: ConfirmingPerson,
    ) -> Any:
        """Close the open item as the person themselves, and read it back.

        The process records the decision first; the person's own session then moves the
        item by compare-and-set, so the engine names them as the decider and a concurrent
        decision wins or loses cleanly.
        """
        refusal = lease_refusal(item, self._clock_ms())
        if refusal is not None and refusal.reason != "approval_pending":
            raise refusal
        assert self._authority is not None
        await self._authority.record(
            item,
            tenant=binding.tenant,
            subject=binding.principal,
            proposer=binding.principal,
            gate=deciding_gate(binding, gate),
            expected=approval_grant(plan_ref, binding, gate),
            # Confirmed on the console: arbora's own sign-in, so no client.
            way=Way(here=True, mfa_at_ms=person.mfa_at_ms),
            now_ms=self._clock_ms(),
        )
        await person.transition(
            tenant=binding.tenant,
            lease_id=approval_id_for(plan_ref),
            expected_revision=int(item["revision"]),
            to="consumed",
            idempotency_key=key_of_attempt("own-confirmation", plan_ref),
        )
        return await self._item(plan_ref, binding)


#: The refusals that only say that a person has to approve, and what each says about the
#: rule. Whatever else refuses a plan refuses it under the bypass too, also a rule that can
#: not be read: it may ask for two people.
_NO_RULE = "no approval rule covers this operation"
_UNREADABLE = "the approval gate is unreadable"
_WAITS: Mapping[Any, str] = MappingProxyType(
    {"approval_pending": "read", _NO_RULE: "none"}
)


#: What earlier calls say when no person has to look at them first.
_NO_LOOK_NEEDED = frozenset({Earlier.NONE, Earlier.RUNNING})


def _unreadable_gate(unreadable: bool) -> OpError | None:
    return OpError("UNAVAILABLE", {"reason": _UNREADABLE}) if unreadable else None


def _used_at(plan: Any) -> int:
    """When the engine consumed ``plan``; one that was never used supports no call."""
    state = plan_state(plan, 0) if isinstance(plan, Mapping) else PlanState.EXPIRED
    if state in {PlanState.ISSUED, PlanState.EXPIRED}:
        raise ApprovalRefusal("PLAN_EXPIRED", "plan_not_used")
    return int(plan["updated_at_ms"])


def _no_authority() -> ApprovalRefusal:
    return ApprovalRefusal(
        "APPROVAL_REQUIRED",
        "approval_authority_unavailable",
        "an operator binds the engine's identity directory",
    )


def _judged_class(binding: PlanBinding, gate: GateResolution | None) -> str:
    """The action class whose rule is missing: the called tool, else the operation."""
    return shown_class((gate.subject if gate else "") or binding.op_id)


_WHERE_TO_DECIDE = "approvals.decide, or the console approvals inbox"


def _another_gate(issued: Mapping[str, Any], now: Mapping[str, Any]) -> bool:
    """Whether the rule of now is not the one that the plan was issued under.

    A plan may have less time than its rule gives, because its run ends sooner. It never
    has more.
    """
    time_, ends = "gate_expires_in_ms", issued.get("gate_expires_in_ms")
    if not isinstance(ends, int) or ends > now.get(time_, 0):
        return True
    return {**issued, time_: 0} != {**now, time_: 0}


def gate_refusal(
    grant: Mapping[str, Any], binding: PlanBinding, gate: GateResolution | None
) -> OpError | None:
    """The stored gate must be the gate of now, and nothing else may be on the lease."""
    if gate is None:
        stored: dict[str, Any] = {}
        gated = grant.get("gate_source") in ASKING_SOURCES
    else:
        stored = gate.as_grant()
        gated = gate.asks
    if not gated and _needs_approval(binding):
        return _no_gate_refusal(binding, _judged_class(binding, gate))
    if gate is None and gated:
        return OpError("PLAN_STALE", {"reason": _UNREADABLE})
    rest = {k: v for k, v in grant.items() if k not in binding.as_grant()}
    rest.pop(_SEALED, None)
    if gate is not None and _another_gate(rest, stored):
        return OpError("PLAN_STALE", {"reason": "the approval gate changed"})
    return None


def _own_may_approve(
    binding: PlanBinding, gate: GateResolution, item: Any, person: ConfirmingPerson
) -> bool:
    """Whether the person's own confirmation may stand for the approval at all."""
    return _MAY_APPROVE[person.standing](binding, gate, item, person)


def _role_may_approve(
    binding: PlanBinding, gate: GateResolution, item: Any, person: ConfirmingPerson
) -> bool:
    """Whether a signed-in person's console confirmation may.

    Only for a plan still waiting, destructive or admin, not money, under a one-approver
    gate whose role the person's token carries. The directory decides after this.
    """
    held = bool(person.roles & set(gate.approver_roles))
    return held and _waiting(item) and _single_destructive(binding, gate)


def _local_may_approve(
    binding: PlanBinding, gate: GateResolution, item: Any, person: ConfirmingPerson
) -> bool:
    """The same for the one person of an installation without sign-in, who has no roles."""
    return _waiting(item) and _asked_directly(binding, gate)


def _may_not_approve(*_asked: Any) -> bool:
    """Nothing that a program without sign-in sends approves; it can be an agent.

    What a signed-in person sends from the web page does not either; see
    :func:`_answers_run`.
    """
    return False


_MAY_APPROVE = MappingProxyType(
    {
        PersonStanding.CONSOLE: _role_may_approve,
        PersonStanding.LOCAL: _local_may_approve,
        PersonStanding.PROGRAM: _may_not_approve,
        PersonStanding.SESSION: _may_not_approve,
    }
)


def _answers_run(
    binding: PlanBinding, gate: GateResolution | None, person: ConfirmingPerson | None
) -> bool:
    """Whether the yes of ``person`` is enough for this plan of their own run.

    They could do this ordinary write themselves with one confirmation, so their word to
    the run's question counts as that. A stored rule, a connector call, money and a
    destructive or administrative operation keep their approver.
    """
    if person is None or person.standing not in _SIGNED_IN:
        return False
    grant = {**binding.as_grant(), **({} if gate is None else gate.as_grant())}
    return is_answered_by(grant, person.standing, person.second_factor_at_ms)


_SIGNED_IN = frozenset({PersonStanding.SESSION, PersonStanding.CONSOLE})


def is_answered_by(
    grant: Mapping[str, Any],
    standing: PersonStanding = PersonStanding.SESSION,
    second_factor_at_ms: int | None = None,
) -> bool:
    """Whether the word of the signed-in person who asked is enough for this plan."""
    run = standing is PersonStanding.SESSION and is_run_question(grant)
    return run or _is_own_thing(grant, second_factor_at_ms)


def _is_own_thing(grant: Mapping[str, Any], second_factor_at_ms: int | None) -> bool:
    """Whether the person removes only what is theirs, under no rule of an operator.

    An operator's rule, two people and money keep their approver (ARBORA-OPS-R918.81).
    """
    judge = _OWN_THING.get(str(grant.get("own_thing") or ""))
    if judge is None or not judge(second_factor_at_ms):
        return False
    kept = (is_payment(grant), bool(grant.get("inner")), grant.get("gate_two_person"))
    return not any(kept) and grant.get("gate_by_operator") is False


def _is_fresh(second_factor_at_ms: int | None) -> bool:
    if second_factor_at_ms is None:
        return False
    age_ms = time.time_ns() // 1_000_000 - second_factor_at_ms
    return 0 <= age_ms <= OWN_FACTOR_FRESH_MS


#: How long a second factor counts for the removal of one's own sign-in method.
OWN_FACTOR_FRESH_MS = 300_000
_OWN_THING: Mapping[str, Callable[[int | None], bool]] = MappingProxyType(
    {OwnThing.CONFIRMED: lambda _: True, OwnThing.FRESH_FACTOR: _is_fresh}
)


def is_run_question(grant: Mapping[str, Any]) -> bool:
    """Whether a run asked for an ordinary write that has only the built-in rule."""
    apart = is_payment(grant) or bool(grant.get("inner"))
    ordinary = grant.get("effect") == "write" and bool(grant.get("asked_by_run"))
    return grant.get("gate_source") == "builtin" and ordinary and not apart


def _asked_directly(binding: PlanBinding, gate: GateResolution) -> bool:
    """Whether the local person asked for this themselves, so confirming it is enough.

    What a run asked for is decided on arbora's page, and money keeps its own rules.
    """
    by_run = binding.asked_by_run or binding.asked_over == AGENT_RUN
    apart = is_payment(binding.as_grant()) or gate.two_person
    return not (by_run or apart)


def _is_own_act(grant: Mapping[str, Any]) -> bool:
    """Whether the plan is for something that a person does themselves."""
    said = (
        grant.get("only_a_person") != "",
        needs_a_person(str(grant.get("inner") or "")),
        # An operator's rule names who decides; a plan that does not say it waits.
        grant.get("gate_by_operator") is not False,
        is_own_act(str(grant.get("op_id") or "")),
        # Without the fresh sign-in an operator decides, and no switch does.
        grant.get("own_thing") == OwnThing.FRESH_FACTOR,
        # What administers arbora is a person's own act, whatever its name is.
        grant.get("effect") == "admin",
    )
    return any(said)


def _only_a_person(grant: Mapping[str, Any]) -> bool:
    """Whether arbora never approves this plan by itself, whatever is switched on."""
    act = Act(
        pays=is_payment(grant),
        two_people=grant.get("gate_two_person") is True,
        persons_own=_is_own_act(grant),
    )
    return not bypass_covers(act)


def _asked_at(plan: Mapping[str, Any]) -> int:
    """When the engine issued ``plan``; an unknown time is before every bypass."""
    return int(plan.get("issued_at_ms") or 0)


def _open(item: Any, now_ms: int) -> bool:
    """Whether an approval item still waits for a decision."""
    if not _waiting(item):
        return False
    ends = (item.get("expires_at_ms"), item.get("hard_expires_at_ms"))
    return now_ms < min(int(end or 0) for end in ends)


def _waiting(item: Any) -> bool:
    return isinstance(item, Mapping) and item.get("status") == "active"


def _single_destructive(binding: PlanBinding, gate: GateResolution) -> bool:
    """A destructive or admin plan, not money, under a one-approver gate."""
    return (
        binding.effect in {"destructive", "admin"}
        and not is_payment(binding.as_grant())
        and not gate.two_person
    )


#: The bypass covers the plan, and an earlier call of the same tool has no answer.
_LOOK_FIRST = (
    "An earlier call of this tool brought no certain answer. Look at the target first: "
    "the change may be there already."
)
#: The bypass covers the plan, and an earlier call of the same tool is not over.
EARLIER_CALL_RUNS = "earlier_call_runs"
_TRY_LATER = "An earlier call of this tool is still running. Try again later."
_BECAUSE_OF: Mapping[Earlier | None, Mapping[str, str]] = MappingProxyType(
    {
        Earlier.TO_CHECK: {"next_step": _LOOK_FIRST},
        Earlier.RUNNING: {"reason": EARLIER_CALL_RUNS, "next_step": _TRY_LATER},
    }
)


def _still_running(earlier: Earlier | None) -> OpError | None:
    """One call of a tool at a time under the bypass; a repeat asks nobody."""
    if earlier is not Earlier.RUNNING:
        return None
    return OpError("CAPACITY_THROTTLED", dict(_BECAUSE_OF[earlier]))


_FACTOR_FIRST: Mapping[str, Mapping[str, str]] = MappingProxyType(
    {
        OwnThing.FRESH_FACTOR: {
            "next_step": "Sign in again with your second factor and send this plan "
            "again, or ask an operator to approve it."
        }
    }
)


def _wait_details(grant: Mapping[str, Any], plan_ref: str) -> dict[str, Any]:
    return {
        "reason": "approval_pending",
        "approver_roles": list(grant.get("approver_roles") or ()),
        "approval_id": approval_id_for(plan_ref),
        "where": _WHERE_TO_DECIDE,
        **_FACTOR_FIRST.get(grant.get("own_thing", ""), {}),
    }


def _with_approvers(
    refused: ApprovalRefusal, plan_ref: str, gate: GateResolution
) -> OpError:
    """The refusal of a plan, with who can approve it and where."""
    if refused.code not in {"APPROVAL_REQUIRED", "SELF_APPROVAL"}:
        return OpError(refused.code, refused.details())
    return OpError(
        "APPROVAL_REQUIRED",
        {
            **refused.details(),
            "approver_roles": list(gate.approver_roles),
            "approval_id": approval_id_for(plan_ref),
            "where": _WHERE_TO_DECIDE,
        },
    )


def _with_page(refused: OpError, person: ConfirmingPerson | None) -> OpError:
    """The refusal of a program's own confirmation, with the page that counts."""
    program = person is not None and person.standing is PersonStanding.PROGRAM
    details = refused.details or {}
    if not program or details.get("reason") != "approval_pending":
        return refused
    page = how_to_decide(str(details["approval_id"]))
    return OpError(refused.code, {**details, **page})


#: What a person can do about a call without a rule, and about an order or a transfer.
_WHERE = (
    "a signed-in person with the role operator stores the missing approval rule for {} "
    "with approvals.rules.set",
    "arbora carries out no order and no transfer in this version, also with an approval "
    "rule for {}; carry it out at the exchange or the bank",
)


def _stays_closed(binding: PlanBinding) -> bool:
    """Whether a payment is refused and not asked about.

    A connector call that pays and asks a person has the built-in rule. One that comes here
    without it places an order or moves funds, and the order outlet lets none of them out.
    """
    asks = bool(json.loads(binding.inner or "{}").get("built_in_rule"))
    return is_payment(binding.as_grant()) and not asks


def _no_gate_refusal(binding: PlanBinding, action_class: str) -> OpError:
    return OpError(
        "APPROVAL_REQUIRED",
        {
            "reason": _NO_RULE,
            "approver_roles": [OPERATOR_ROLE],
            "where": _WHERE[_stays_closed(binding)].format(action_class),
            "op": binding.op_id,
            "action_class": action_class,
        },
    )


def _needs_approval(binding: PlanBinding) -> bool:
    """A plan that causes irreversible loss or moves money is never ungated.

    Only what root of the host allowed already has that approval (ARBORA-OPS-R918.29.1).
    """
    return binding.op_id not in ALLOWED_BY_THE_HOST and _is_grave(binding)


def _is_grave(binding: PlanBinding) -> bool:
    effects = {binding.effect, inner_effect_of(binding.inner)}
    grave = not effects.isdisjoint({"destructive", "admin"})
    return grave or is_payment(binding.as_grant())


def _unopened(cause: Exception) -> OpError:
    """Why sealed arguments stay closed: another key sealed them, or they are damaged."""
    if isinstance(cause, InvalidTag):
        return OpError("PLAN_STALE", {"reason": SEALED_BY_ANOTHER})
    return OpError("PLAN_MISMATCH")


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
        gate: GateResolution | None = None,
        person: ConfirmingPerson | None = None,
        session: Any = None,
        gate_unreadable: bool = False,
    ) -> OpError | None: ...

    async def confirm_own(
        self,
        plan_ref: str,
        binding: PlanBinding,
        gate: GateResolution,
        person: ConfirmingPerson,
        *,
        session: Any = None,
    ) -> OpError | None: ...

    async def approval_of(
        self,
        plan_ref: str,
        binding: PlanBinding,
        gate: GateResolution,
        session: Any = None,
    ) -> Approved: ...
