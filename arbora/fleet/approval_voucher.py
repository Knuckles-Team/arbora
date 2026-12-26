"""The voucher that arbora signs for one approved call (ARBORA-FLEET-R103.5).

A connector without an identity of its own can not ask arbora who approved a call. arbora
shares a secret with it instead: a new one for each start of a child process, or the one
that the fleet file names for a connector on a port. When the session of the call is open
and nothing but the call itself is left, arbora uses the approval up and signs a voucher
with that secret. The connector checks it by itself and takes it once.

A voucher opens one call for some seconds to whoever holds it. So it goes into the
metadata of that call and nowhere else, and a key stays with the session it belongs to.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import secrets
import weakref
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any

from scion_sdk.mcp.approval import ApprovalVerdict
from scion_sdk.mcp.approval_voucher import (
    VOUCHER_KEY_SETTING,
    VoucherActor,
    issue_voucher,
)

from arbora.api.domain.fleet.approval_proof_models import (
    ApprovedPlan,
    ProofRefused,
    Redeemed,
)
from arbora.core.answer_json import answer_default
from arbora.core.settings import RuntimeConfig
from arbora.fleet.approval_proof import ApprovalUse
from arbora.fleet.server_class import ConnectionPolicy, ServerClass, policy_for
from arbora.fleet.server_registry import ServerRegistration
from arbora.run_origin import AGENT_RUN

__all__ = [
    "ApprovalVouchers",
    "SessionKeys",
    "new_key",
    "voucher_for",
    "with_child_key",
]

logger = logging.getLogger(__name__)

#: The name under which arbora knows the connector; the voucher states it.
_CONNECTOR_SETTING = "CONNECTOR_APPROVAL_CONNECTOR"


def new_key() -> str:
    """The key of one child process that is about to start."""
    return secrets.token_urlsafe(32)


def with_child_key(
    environment: Mapping[str, str], policy: ConnectionPolicy, key: str
) -> dict[str, str]:
    """The environment of a connector's process with its key; of no other server's."""
    found = policy.registration
    if policy.server_class is not ServerClass.CONNECTOR or found is None:
        return dict(environment)
    return {
        _CONNECTOR_SETTING: found.name,
        **environment,
        VOUCHER_KEY_SETTING: key,
    }


@dataclass(frozen=True, slots=True)
class _Running:
    """The connector at the other end of one session, as it was when the session opened."""

    registration: ServerRegistration
    #: Reads the key; a named one may be in a remote store. Empty: it shares none.
    read_key: Callable[[], str]

    @property
    def connector(self) -> str:
        return self.registration.name

    @property
    def digest(self) -> str:
        text = json.dumps(self._facts(self.registration), default=answer_default)
        return hashlib.sha256(text.encode()).hexdigest()

    @staticmethod
    def _facts(item: ServerRegistration) -> tuple[Any, ...]:
        return (
            item.name,
            item.kind,
            item.desired,
            item.package,
            item.endpoint_fields(),
        )

    def matches(self, registration: Any) -> bool:
        """Whether this is still the deployed connector, and it may be used."""
        return (
            registration is not None
            and registration.kind == "connector"
            and registration.wanted
            and not registration.proof_failed
            and self._facts(registration) == self._facts(self.registration)
        )


class SessionKeys:
    """Which key belongs to which open session; a key is forgotten with its session."""

    __slots__ = ("_held",)

    def __init__(self) -> None:
        self._held: weakref.WeakKeyDictionary[Any, _Running] = (
            weakref.WeakKeyDictionary()
        )

    def keep(
        self, session: Any, policy: ConnectionPolicy, key: str, config: RuntimeConfig
    ) -> None:
        """Remember the connector, with its key or where the one of a port is named."""
        found = policy.registration
        if policy.server_class is not ServerClass.CONNECTOR or found is None:
            return
        self._held[session] = _Running(found, _key_reader(found, key, config))

    def of(self, session: Any) -> _Running | None:
        return self._held.get(session)


def _key_reader(
    found: ServerRegistration, key: str, config: RuntimeConfig
) -> Callable[[], str]:
    """The key of a started child, the one that a port names, or none."""
    if found.voucher_key_ref and not key:
        return lambda: _named(found, config)
    return lambda: key


def _named(registration: ServerRegistration, config: RuntimeConfig) -> str:
    from arbora.fleet.listener_key import read_named_key

    return read_named_key(registration, registration.voucher_key_ref, config)


#: Signs for the running approved call; empty for every other call.
_Sign = Callable[[_Running, str, Mapping[str, Any]], Awaitable[str]]
_SIGNER: ContextVar[_Sign | None] = ContextVar("arbora_approval_voucher", default=None)


async def voucher_for(
    keys: SessionKeys, session: Any, tool: str, arguments: Mapping[str, Any]
) -> str:
    """The voucher of the running call for exactly this open session, or empty.

    A connector that shares no key gets none, but its call is judged the same way.
    It uses the approval up, so it is asked for once, directly before the call.

    Raises:
        ProofRefused: the approval does not count, or was used before. Nothing was sent.
    """
    sign, running = _SIGNER.get(), keys.of(session)
    if sign is None:
        return ""
    if running is None:
        raise ProofRefused("POLICY_DENIED", "not a session of a deployed connector")
    return await sign(running, tool, arguments)


def _actor(plan: ApprovedPlan) -> VoucherActor:
    """Who started the call: a run is not the person for whom it works."""
    binding = plan.binding
    run = str(getattr(binding, "asked_by_run", "") or "")
    if run or getattr(binding, "asked_over", "") == AGENT_RUN:
        return VoucherActor(
            id=run or AGENT_RUN,
            name=f"an agent run for {plan.caller}",
            kind="agent",
            local_person=False,
        )
    return VoucherActor(
        id=plan.caller,
        name=plan.caller,
        kind=str(getattr(binding, "principal_kind", "") or "unknown"),
        local_person=plan.by_local_person,
    )


def _verdict(answer: Redeemed) -> ApprovalVerdict:
    return ApprovalVerdict(
        approver=answer.approver,
        person=answer.person,
        own_approval=answer.own_approval,
        sole_approver_in_person=answer.sole_approver_in_person,
        standing_approval=answer.standing_approval,
    )


class ApprovalVouchers(ApprovalUse):
    """Signs one voucher for each approved call of a connector that shares a key."""

    def covers(self, _tenant: str, connector: str) -> bool:
        """Whether ``connector`` can have a key; an external server never gets a voucher."""
        return policy_for(connector).server_class is ServerClass.CONNECTOR

    @contextlib.asynccontextmanager
    async def opened(
        self,
        plan: ApprovedPlan,
        connector: str,
        tool: str,
        arguments: Mapping[str, Any],
        *,
        lifetime_s: int,
    ) -> AsyncIterator[str]:
        """The reference of the approval; the transport asks for the voucher itself."""

        async def sign(running: _Running, called: str, sent: Mapping[str, Any]) -> str:
            if (running.connector, called) != (connector, tool):
                raise ProofRefused("APPROVAL_REQUIRED", "another connector or tool")
            if sent != arguments:
                raise ProofRefused("APPROVAL_REQUIRED", "other arguments")
            return await self._signed(plan, running, tool, sent, lifetime_s)

        token = _SIGNER.set(sign)
        try:
            yield plan.approval_id
        finally:
            _SIGNER.reset(token)

    async def _signed(
        self,
        plan: ApprovedPlan,
        running: _Running,
        tool: str,
        arguments: Mapping[str, Any],
        lifetime_s: int,
    ) -> str:
        """Use the approval up, then sign; the key is read first, because it can fail.

        Whether the approval counts is judged once more here, directly before the call.
        So this also happens for a connector without a key, which then gets no voucher.
        """
        key = await _read(running)
        issued, _evidence = await self._issue(
            plan, running, tool, arguments, lifetime_s
        )
        try:
            answer = await self._use(issued, secrets.token_hex(16))
        except ProofRefused:
            await self._void(issued)
            raise
        return _voucher(key, plan, running, tool, arguments, answer) if key else ""


def _voucher(
    key: str,
    plan: ApprovedPlan,
    running: _Running,
    tool: str,
    arguments: Mapping[str, Any],
    answer: Redeemed,
) -> str:
    try:
        return issue_voucher(
            key,
            connector=running.connector,
            tenant=plan.tenant,
            actor=_actor(plan),
            tool=tool,
            arguments=arguments,
            approval_id=plan.approval_id,
            plan_digest=str(getattr(plan.binding, "params_digest", "") or ""),
            verdict=_verdict(answer),
        )
    except ValueError:  # its text can hold the values
        raise ProofRefused("APPROVAL_REQUIRED", "no voucher can be made") from None


async def _read(running: _Running) -> str:
    try:
        return await asyncio.to_thread(running.read_key)
    except Exception:
        logger.warning(
            "%s: the voucher key is not readable", running.connector, exc_info=True
        )
        raise ProofRefused("APPROVAL_REQUIRED", "no voucher key") from None
