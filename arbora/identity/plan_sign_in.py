"""A fresh sign-in as the confirmation of one held plan or one approval (R918.12.2, .3).

The page shows a held plan. The person signs in again at the provider for exactly it, and
the call may start within five minutes, once, in the same browser. What the page knows of
the plan is computed anew at each step, so a changed plan ends the confirmation.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from .fresh_flow import FreshFlow, FreshFlowRefused, cookie_digest
from .fresh_sign_in import (
    FreshBinding,
    FreshSignIn,
    FreshSignInRefused,
    RequiredMethods,
    proves_second_factor,
)
from .sign_in_checks import SignInMisconfigured

__all__ = [
    "APPROVE",
    "CALL",
    "PlanSignIn",
    "PlanSignInRefused",
    "ShownPlan",
    "plan_sign_in",
    "required",
]

#: What a sign-in is for: the call of a held plan, or the approval of one request.
CALL, APPROVE = "call", "approve"

_HOST_WAY = (
    "Nothing was changed. On the host of arbora, the command arbora-identity does without "
    "this confirmation what it offers."
)
_SENTENCES = MappingProxyType(
    {
        "auth_time_missing": "The identity provider does not say when you signed in, so "
        "arbora can not tell that it was now. The operator can add the claim auth_time at "
        f"the provider. {_HOST_WAY}",
        "auth_time_before_start": "The identity provider did not ask you to sign in again. "
        f"{_HOST_WAY}",
        "auth_time_old": "This sign-in is more than five minutes old. Confirm again.",
        "auth_time_future": "The clocks of arbora and of the identity provider differ too "
        "much. Nothing was changed.",
        "other_person": "Somebody else signed in for this confirmation. Nothing was changed.",
        "changed": "This request is not the one that you confirmed. Nothing was changed.",
        "wrong_purpose": "This sign-in was for something else. Nothing was changed.",
        "strength_missing": "This installation demands a stronger sign-in for changes like "
        "this one. Nothing was changed.",
    }
)


class PlanSignInRefused(PermissionError):
    """The person did not confirm this plan; the sentence is for them."""

    def __init__(self, reason: str, sentence: str) -> None:
        super().__init__(reason)
        self.reason, self.sentence = reason, sentence


@dataclass(frozen=True, slots=True)
class ShownPlan:
    """One held plan or one request for approval as the page shows it, and who looks."""

    tenant: str
    #: The plan, or the approval item.
    plan_ref: str
    #: What the page shows: the operation and its arguments.
    content: Mapping[str, Any]
    person: str
    #: The account at the provider, from the verified token of this request.
    subject: str
    purpose: str = CALL

    def digest(self) -> str:
        text = json.dumps(self.content, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(text.encode()).hexdigest()


def _method(fresh: FreshSignIn) -> str:
    """How the provider says that the person signed in, for the audit record."""
    named = [f"acr={fresh.acr}"] if fresh.acr else []
    if fresh.amr:
        named.append(f"amr={' '.join(fresh.amr)}")
    return "; ".join(named)[:256]


class PlanSignIn:
    """Start at the page, answer of the provider, and the one use."""

    def __init__(self, flow: Callable[[], FreshFlow], provider: str) -> None:
        self._flow, self._provider = flow, provider

    def _binding(self, plan: ShownPlan, browser: str, started: int) -> FreshBinding:
        return FreshBinding(
            purpose=plan.purpose,
            tenant=plan.tenant,
            reference=plan.plan_ref,
            shown_digest=plan.digest(),
            person=plan.person,
            provider=self._provider,
            subject=plan.subject,
            cookie_sha256=browser,
            started_at_ms=started,
        )

    async def start(self, plan: ShownPlan, cookie: str) -> str:
        """The provider's address, where the person signs in for ``plan``."""
        with _refusals():
            flow = self._flow()
            binding = self._binding(plan, cookie_digest(cookie), flow.now_ms())
            return await flow.start(binding, cookie)

    async def complete(
        self,
        query: Mapping[str, str],
        cookie: str,
        shown: Callable[[str, str], Awaitable[ShownPlan]],
    ) -> tuple[FreshBinding, str]:
        """What the provider's answer confirms, and the proof for the browser."""

        async def binding_of(
            purpose: str, reference: str, browser: str, started: int
        ) -> FreshBinding:
            return self._binding(await shown(purpose, reference), browser, started)

        with _refusals():
            binding, proof = await self._flow().complete(query, cookie, binding_of)
        return binding, f"{binding.started_at_ms}.{proof}"

    async def spend(
        self, plan: ShownPlan, proof: str, cookie: str
    ) -> tuple[int, str, bool]:
        """Use the proof up: when and how the person signed in, and with two factors.

        The second factor is judged by what the installation demands now.
        """
        started, _, name = proof.partition(".")
        if not started.isdecimal() or int(started) <= 0:
            raise _refused(FreshFlowRefused("FRESH_SIGN_IN_SPENT"))
        binding = self._binding(plan, cookie_digest(cookie), int(started))
        with _refusals():
            fresh = await self._flow().spend(name, cookie, binding)
        second = proves_second_factor(fresh, required())
        return fresh.auth_time_ms, _method(fresh), second


def _refused(fault: Exception) -> PlanSignInRefused:
    if isinstance(fault, FreshSignInRefused):
        return PlanSignInRefused(fault.reason, _SENTENCES[fault.reason])
    if isinstance(fault, FreshFlowRefused):
        return PlanSignInRefused(fault.code.lower(), fault.sentence)
    return PlanSignInRefused("not_set_up", f"{fault} {_HOST_WAY}")


class _refusals:
    """The refusals of the sign-in inside, with a sentence for the person."""

    def __enter__(self) -> None:
        return None

    def __exit__(self, _kind: Any, fault: Any, _trace: Any) -> None:
        if isinstance(
            fault, FreshSignInRefused | FreshFlowRefused | SignInMisconfigured
        ):
            raise _refused(fault) from None


def required() -> RequiredMethods:
    """What the operator demands of such a sign-in; nothing when neither is set."""
    from arbora.core.environment import read_env

    acr = str(read_env("ARBORA_CONFIRM_ACR") or "")
    amr = str(read_env("ARBORA_CONFIRM_AMR") or "")
    return RequiredMethods(tuple(acr.split()), tuple(amr.split()))


def plan_sign_in(
    config: Any,
    broker: Callable[[], Awaitable[Mapping[str, Any]]],
    *,
    connect: Callable[[], Awaitable[Any]],
    graph: str,
) -> PlanSignIn:
    """The confirmation of plans beside this host's identity provider."""
    from .deployment_settings import provider_of
    from .fresh_flow import EngineSeals, fresh_client
    from .oidc_transport import HttpOidcTransport

    seals, transport = EngineSeals(connect, graph, broker), HttpOidcTransport()

    def flow() -> FreshFlow:
        return FreshFlow(seals, transport, fresh_client(config), required=required())

    return PlanSignIn(flow, provider_of(config)[0])
