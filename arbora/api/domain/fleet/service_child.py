"""Durable, owner-stamped service child execution contract.

The existing shared multiplexer runtime is intentionally not adapted here: its
transient-death retry cannot prove whether a service child performed an effect.
A serving root must bind a durable journal and a typed one-shot transport.
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, replace
from typing import Any, Protocol

from arbora.api.domain.fleet.approval_meta import approval_kwargs
from arbora.api.invoke.steps import surface_caller_admitted
from arbora.security.anonymous import admitted_actor
from arbora.security.session import scopes_in_claims

logger = logging.getLogger(__name__)


class ServiceChildOutcomeUnknown(RuntimeError):
    """The child may have performed the effect; recovery must inspect its record."""

    def __init__(self, message: str, *, recovery_ref: str = "") -> None:
        self.recovery_ref = recovery_ref
        super().__init__(message)


@dataclass(frozen=True, slots=True)
class ServiceChildRecord:
    record_id: str
    owner_ref: str
    principal: str
    tenant: str
    server: str
    tool: str
    subject_id: str
    argument_digest: str
    request_id: str
    audit_params_sha256: str
    policy_revision: str
    registry_revision: str
    scopes_sha256: str

    @property
    def target(self) -> str:
        return f"fleet:{self.server}/{self.tool}"


@dataclass(frozen=True, slots=True)
class DurableReservation:
    record_id: str
    owner_ref: str
    target: str
    subject_id: str
    audit_ref: str
    recovery_ref: str
    durable: bool
    created: bool


class ServiceChildJournal(Protocol):
    """Medulla-backed store must persist before dispatch and retain unknown outcomes."""

    async def reserve(
        self, record: ServiceChildRecord, caller: Any
    ) -> DurableReservation: ...

    async def get(self, record_id: str, caller: Any) -> Mapping[str, Any] | None: ...

    async def succeeded(
        self, record_id: str, result_digest: str, caller: Any
    ) -> bool: ...

    async def outcome_unknown(
        self, record_id: str, reason: str, caller: Any
    ) -> bool: ...


class ServiceChildTransport(Protocol):
    """One child attempt; never calls ChildRuntime.call_tool's retry loop."""

    async def call_service_child_once(
        self, record: ServiceChildRecord, arguments: Mapping[str, Any], **forwarded: str
    ) -> Any: ...


ToolFor = Callable[[Any, str, str], Awaitable[Any]]


def _caller_owner_matches(
    caller: Any, actor: Any, session: Any, owner_ref: str
) -> bool:
    """Match the admitted identity, tenant and request to its durable owner."""
    return (
        str(actor.actor_id) == caller.principal
        and str(actor.tenant_id) == caller.tenant
        and str(session.tenant) == caller.tenant
        and isinstance(caller.request_id, str)
        and bool(caller.request_id)
        and owner_ref == _owner_ref(caller.principal)
    )


def _digest(value: Any) -> str:
    model_dump = getattr(value, "model_dump", None)
    if callable(model_dump):
        value = model_dump(mode="json", by_alias=True)
    try:
        encoded = json.dumps(
            value,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        ).encode()
    except (TypeError, ValueError) as exc:
        raise ValueError("service child payload is not JSON") from exc
    if len(encoded) > 4 * 1024 * 1024:
        raise ValueError("service child payload exceeds boundary")
    return hashlib.sha256(encoded).hexdigest()


def _owner_ref(principal: str) -> str:
    return "principal:sha256:" + hashlib.sha256(principal.encode()).hexdigest()


def _require_current_revision(registry_digest: str, caller: Any) -> str:
    """Validate ``registry_digest`` shape and its matching, current policy
    revision; return the verified policy revision."""
    policy_revision = getattr(caller, "policy_revision", None)
    if (
        not isinstance(registry_digest, str)
        or len(registry_digest) != 64
        or not all(char in "0123456789abcdef" for char in registry_digest)
        or not isinstance(policy_revision, str)
        or not policy_revision
        or caller.engine_claims.get("policy_version") != policy_revision
    ):
        raise PermissionError("service child authority revision is unavailable")
    return policy_revision


def _require_admitted_service_tool(item: Any, caller: Any) -> None:
    if (
        item.credential_mode != "service"
        or not item.subject_id
        or not item.executor_scopes
        or not item.required_scopes.issubset(caller.effective_scopes)
    ):
        raise PermissionError("service child authority is incomplete")


def _consistent_scope_carrier_digest(caller: Any) -> str:
    """Validate the caller's verified-claim scope carrier matches its
    effective scopes exactly; return its canonical digest."""
    carrier_scopes = caller.engine_claims.get("scopes")
    if (
        not isinstance(carrier_scopes, list)
        or not all(isinstance(scope, str) and scope for scope in carrier_scopes)
        or frozenset(carrier_scopes)
        != scopes_in_claims(caller.session, caller.effective_scopes)
    ):
        raise PermissionError("service child caller scope carrier is inconsistent")
    return hashlib.sha256(
        json.dumps(
            sorted(carrier_scopes),
            separators=(",", ":"),
            ensure_ascii=False,
        ).encode()
    ).hexdigest()


async def _record_outcome_unknown_best_effort(
    journal: ServiceChildJournal, record_id: str, reason: str, caller: Any
) -> None:
    """Best-effort durable recovery marker.

    A failure here must never shadow the primary
    :class:`ServiceChildOutcomeUnknown` the caller raises regardless; it is
    only logged so a failing journal stays visible to operators.
    """
    try:
        await journal.outcome_unknown(record_id, reason, caller)
    except Exception as journal_exc:
        logger.warning(
            "service child outcome_unknown journal write failed "
            "(record_id=%s, exception_type=%s); the primary "
            "ServiceChildOutcomeUnknown is raised regardless",
            record_id,
            type(journal_exc).__name__,
            exc_info=True,
        )


def _reports_child_error(result: Any) -> bool:
    if isinstance(result, Mapping):
        return bool(result.get("isError", result.get("is_error", False)))
    return bool(getattr(result, "is_error", getattr(result, "isError", False)))


def _reservation_shape_valid(receipt: DurableReservation) -> bool:
    return (
        isinstance(receipt, DurableReservation)
        and receipt.durable is True
        and type(receipt.created) is bool
        and isinstance(receipt.record_id, str)
        and len(receipt.record_id) == 64
        and all(char in "0123456789abcdef" for char in receipt.record_id)
        and bool(receipt.recovery_ref)
    )


def _reservation_matches_record(
    record: ServiceChildRecord, receipt: DurableReservation
) -> bool:
    return (
        receipt.owner_ref == record.owner_ref
        and receipt.target == record.target
        and receipt.subject_id == record.subject_id
        and receipt.audit_ref == record.request_id
    )


class ServiceChildAdapter:
    """Record a verified owner and target before exactly one child attempt."""

    def __init__(
        self,
        *,
        journal: ServiceChildJournal,
        transport: ServiceChildTransport,
        admitted_tool: ToolFor,
    ) -> None:
        self._journal = journal
        self._transport = transport
        self._admitted_tool = admitted_tool

    async def __call__(
        self,
        server: str,
        tool: str,
        arguments: Mapping[str, Any],
        caller: Any,
        owner_ref: str,
        registry_digest: str,
        *,
        approval_ref: str = "",
    ) -> Any:
        self._verify_caller(caller, owner_ref)
        policy_revision = _require_current_revision(registry_digest, caller)
        item = await self._admitted_tool(caller, server, tool)
        _require_admitted_service_tool(item, caller)
        argument_digest = _digest(arguments)
        # The served invoke surface does not exist on this repository yet
        # (ARBORA-FLEET-R012's remaining note); its canonical params digest
        # would compute exactly this same sorted-JSON sha256, so this reuses
        # the one local canonical-digest helper rather than depend on a
        # module that is not buildable here.
        audit_params_sha256 = _digest(
            {"server": server, "tool": tool, "arguments": dict(arguments)}
        )
        scopes_sha256 = _consistent_scope_carrier_digest(caller)
        record_id = _digest(
            {
                "tenant": caller.tenant,
                "owner_ref": owner_ref,
                "request_id": caller.request_id,
                "server": server,
                "tool": tool,
                "arguments": argument_digest,
            }
        )
        record = ServiceChildRecord(
            record_id=record_id,
            owner_ref=owner_ref,
            principal=caller.principal,
            tenant=caller.tenant,
            server=server,
            tool=tool,
            subject_id=item.subject_id,
            argument_digest=argument_digest,
            request_id=caller.request_id,
            audit_params_sha256=audit_params_sha256,
            policy_revision=policy_revision,
            registry_revision=registry_digest,
            scopes_sha256=scopes_sha256,
        )
        reservation = await self._journal.reserve(record, caller)
        if not self._reserved(record, reservation):
            raise RuntimeError("service child durable reservation is invalid")
        if not reservation.created:
            raise ServiceChildOutcomeUnknown(
                "service child request already reserved",
                recovery_ref=reservation.recovery_ref,
            )
        record = replace(record, record_id=reservation.record_id)
        record_id = record.record_id
        try:
            result = await self._transport.call_service_child_once(
                record, arguments, **approval_kwargs(approval_ref)
            )
        except BaseException as exc:
            await _record_outcome_unknown_best_effort(
                self._journal, record_id, type(exc).__name__, caller
            )
            raise ServiceChildOutcomeUnknown(
                "service child outcome requires recovery",
                recovery_ref=reservation.recovery_ref,
            ) from exc
        if _reports_child_error(result):
            await _record_outcome_unknown_best_effort(
                self._journal, record_id, "child_error", caller
            )
            raise ServiceChildOutcomeUnknown(
                "service child reported an uncertain effect",
                recovery_ref=reservation.recovery_ref,
            )
        try:
            stored = await self._journal.succeeded(record_id, _digest(result), caller)
        except Exception as exc:
            await _record_outcome_unknown_best_effort(
                self._journal, record_id, "result_persist_failed", caller
            )
            raise ServiceChildOutcomeUnknown(
                "service child result was not persisted",
                recovery_ref=reservation.recovery_ref,
            ) from exc
        if not stored:
            await _record_outcome_unknown_best_effort(
                self._journal, record_id, "result_persist_failed", caller
            )
            raise ServiceChildOutcomeUnknown(
                "service child result was not persisted",
                recovery_ref=reservation.recovery_ref,
            )
        return result

    @staticmethod
    def _verify_caller(caller: Any, owner_ref: str) -> None:
        session = caller.session
        if not surface_caller_admitted(caller) or session is None:
            raise PermissionError("verified caller session is required")
        session.ensure_authority_current()
        actor = session.actor
        actor.ensure_credential_current()
        if (
            actor.authenticated is not True and not admitted_actor(actor)
        ) or not _caller_owner_matches(caller, actor, session, owner_ref):
            raise PermissionError("service child owner is not verified")

    @staticmethod
    def _reserved(record: ServiceChildRecord, receipt: DurableReservation) -> bool:
        return _reservation_shape_valid(receipt) and _reservation_matches_record(
            record, receipt
        )


def service_child_call_for_mux(
    *, mux: Any, journal: ServiceChildJournal, admitted_tool: ToolFor
) -> ServiceChildAdapter:
    """Refuse the old retrying multiplexer until a one-shot service port exists."""
    if not callable(getattr(mux, "call_service_child_once", None)):
        raise RuntimeError("multiplexer lacks one-shot service child transport")
    return ServiceChildAdapter(
        journal=journal, transport=mux, admitted_tool=admitted_tool
    )
