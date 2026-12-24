"""Governed authority for Arbora semantic connector-pack provisioning.

This module is an AU application adapter, not a second connector-pack
protocol.  The generated ``McpCatalogSnapshotBinding`` and
``AgentLibraryMutationContext`` remain owned by medulla and are direct
runtime dependencies of this port.  AU contributes the verified session and
the existing :class:`ActionPolicy` decision; Arbora contributes the two
authoritative Medulla-bound values that AU cannot derive safely (the current
catalog binding and the EG owner principal).

The returned callable matches scion-sdk's
``PackImportAuthorityResolver`` contract::

    async def resolver(connector: str) -> tuple[binding, context]

No binding or context is issued before the ambient session, required scope,
and an effect-authorizing policy receipt have all been checked.  A missing
generated contract is an installation error; a stale session, provider
failure, malformed binding, or non-opaque principal is a hard error. None is
converted into an empty/default authority.
"""

from __future__ import annotations

import hashlib
import inspect
import re
import secrets
import time
from collections.abc import Awaitable, Callable, Sequence
from typing import TYPE_CHECKING, Any, Protocol, TypeVar

if TYPE_CHECKING:
    # Deferred to a runtime import inside `resolve()` below: this module must
    # stay importable on a profile with no medulla installed (the
    # no-engine CI job collects every test that imports `arbora.api.contracts`
    # transitively, without ever calling this provisioning resolver). The
    # generated contract is still a hard runtime dependency of `resolve()`
    # itself -- `from __future__ import annotations` already makes every
    # annotation below a lazy string, so only the `isinstance`/construction
    # uses inside the function body need the real names.
    from medulla.generated.connector_pack import (
        AgentLibraryMutationContext,
        McpCatalogSnapshotBinding,
    )

from arbora.access.action_policy import (
    DENIAL_RATE_LIMITED,
    ActionDecision,
    ActionPolicies,
    ActionRequest,
)
from arbora.access.action_policy_group import decide_group
from arbora.access.shipped_publications import PACK_IMPORT_KIND
from arbora.security.session import GraphSession, resolve_session

__all__ = [
    "PackImportAuthorityResolver",
    "PackImportDecisions",
    "ProvisioningAuthorityError",
    "ProvisioningRateLimited",
    "decide_pack_imports",
    "pack_import_authority",
]


class ProvisioningAuthorityError(RuntimeError):
    """The verified provisioning authority could not be issued."""


class ProvisioningRateLimited(ProvisioningAuthorityError):
    """The per-target provisioning budget is spent (ARBORA-DEPLOY-R019.3).

    Carries the limit, the window and the seconds until the next run, so the
    refusal names the wait instead of a bare denial.
    """

    code = "PROVISIONING_RATE_LIMITED"

    def __init__(self, *, limit: int, window_s: float, retry_after_s: float) -> None:
        self.limit = limit
        self.window_s = window_s
        self.retry_after_s = retry_after_s
        super().__init__(
            f"{self.code}: {limit} runs per {int(window_s)}s for each target; "
            f"the next run is allowed in {int(retry_after_s) + 1}s"
        )


class _Decision(Protocol):
    """Minimum existing ActionPolicy decision surface used by this adapter."""

    receipt: Any | None

    @property
    def allowed(self) -> bool: ...


class _Policy(Protocol):
    def decide(self, request: ActionRequest) -> _Decision: ...


T = TypeVar("T")
ProvisioningProvider = Callable[[], T | Awaitable[T]]
# A plain (non-annotation) type-alias assignment is evaluated at import time
# even under `from __future__ import annotations`, so the generated names
# cannot appear here directly without forcing the top-of-module import this
# file deliberately defers (see the `TYPE_CHECKING` import above). Static
# checkers see the exact alias; runtime gets an equivalent untyped one.
if TYPE_CHECKING:
    PackImportAuthorityResolver = Callable[
        [str],
        Awaitable[tuple[McpCatalogSnapshotBinding, AgentLibraryMutationContext]],
    ]
else:
    PackImportAuthorityResolver = Callable[[str], Awaitable[tuple[Any, Any]]]

_REQUIRED_SCOPE = "agent:pack-control"
_ACTION_KIND = PACK_IMPORT_KIND
_OPAQUE_PRINCIPAL = re.compile(r"^principal:sha256:[0-9a-f]{64}$")


async def _resolve_provider[T](provider: ProvisioningProvider[T], *, label: str) -> T:
    try:
        value = provider()
        if inspect.isawaitable(value):
            return await value
    except Exception as exc:  # authority providers fail closed
        raise ProvisioningAuthorityError(f"{label} authority is unavailable") from exc
    return value


def opaque_principal(actor_id: str) -> str:
    """Match EG's verified-request persistence principal derivation."""

    normalized = actor_id.strip()
    if not normalized:
        raise ProvisioningAuthorityError("verified actor principal is missing")
    if _OPAQUE_PRINCIPAL.fullmatch(normalized):
        return normalized
    return f"principal:sha256:{hashlib.sha256(normalized.encode('utf-8')).hexdigest()}"


def _connector_name(connector: str) -> str:
    if not isinstance(connector, str):
        raise ProvisioningAuthorityError("connector identity must be text")
    normalized = connector.strip()
    if (
        not normalized
        or len(normalized) > 256
        or any(ord(character) < 0x20 for character in normalized)
    ):
        raise ProvisioningAuthorityError("connector identity is invalid")
    return normalized


def _require_receipt(policy: _Policy, request: ActionRequest) -> tuple[Any, str]:
    """Require an exact effect-authorizing receipt from AU's policy gate."""

    try:
        return _checked_receipt(policy.decide(request), request)
    except ProvisioningAuthorityError:
        raise
    except Exception as exc:  # policy errors deny authority
        raise ProvisioningAuthorityError("provisioning policy is unavailable") from exc


def _checked_receipt(decision: Any, request: ActionRequest) -> tuple[Any, str]:
    """The receipt of a decision, when it authorizes exactly this request."""

    try:
        receipt = decision.receipt
        allowed = bool(decision.allowed)
        reason = str(getattr(decision, "reason", "") or "")[:200]
    except Exception as exc:  # policy errors deny authority
        raise ProvisioningAuthorityError("provisioning policy is unavailable") from exc
    if getattr(decision, "denial", "") == DENIAL_RATE_LIMITED:
        raise ProvisioningRateLimited(
            limit=int(getattr(decision, "rate_max", 0)),
            window_s=float(getattr(decision, "rate_window_s", 0.0)),
            retry_after_s=float(getattr(decision, "retry_after_s", 0.0)),
        )
    if not allowed or receipt is None or not receipt.authorizes_effect:
        # The policy's own reason (e.g. "ledger unreadable: N rows lack label
        # ActionDecision"): a refusal that hides its cause hides the fault.
        raise ProvisioningAuthorityError(
            "connector-pack provisioning is not authorized by policy"
            + (f": {reason}" if reason else "")
        )
    if receipt.request_digest != request.digest():
        raise ProvisioningAuthorityError(
            "provisioning policy receipt is not request-bound"
        )
    receipt_id = str(receipt.receipt_id).strip()
    if not receipt_id:
        raise ProvisioningAuthorityError("provisioning policy receipt has no identity")
    return receipt, receipt_id


def _import_request(session: GraphSession, connector_id: str) -> ActionRequest:
    """The one action an import of this connector asks the policy about."""
    return ActionRequest(
        kind=_ACTION_KIND,
        target=connector_id,
        params={"tenant_id": session.tenant, "scope": _REQUIRED_SCOPE},
        source="arbora",
        reason="authorize semantic connector-pack provisioning",
        actor_id=str(session.actor.actor_id),
    )


def _by_request(decisions: Sequence[ActionDecision]) -> dict[str, ActionDecision]:
    """By request digest, never by position: nobody takes on another's verdict."""
    return {decision.request.digest(): decision for decision in decisions}


def _approved(decisions: Sequence[ActionDecision]) -> frozenset[str]:
    return frozenset(d.request.target for d in decisions if d.approval_id)


class PackImportDecisions:
    """The policy's verdict on each connector of one group, each used once."""

    def __init__(self, decisions: Sequence[ActionDecision]) -> None:
        self._decisions = _by_request(decisions)
        #: Whose verdict rests on an approval, which is good for one import.
        self.approved = _approved(decisions)

    def take(self, request: ActionRequest) -> ActionDecision:
        decision = self._decisions.pop(request.digest(), None)
        if decision is None:
            raise ProvisioningAuthorityError("no policy decision for this connector")
        return decision


def decide_pack_imports(
    engine: Any,
    session: GraphSession,
    connectors: Sequence[str],
    *,
    action_policies: ActionPolicies,
) -> PackImportDecisions:
    """Judge the import of several connectors at once (ARBORA-FLEET-R041.17.5)."""
    verified = resolve_session(session, required_scope=_REQUIRED_SCOPE)
    requests = [_import_request(verified, _connector_name(c)) for c in connectors]
    policy = action_policies.for_engine(engine)
    return PackImportDecisions(decide_group(policy, requests))


def _import_receipt(
    gate: _Policy, decisions: PackImportDecisions | None, request: ActionRequest
) -> tuple[Any, str]:
    """The receipt of the group's verdict on ``request``, or of a decision made now."""
    if decisions is None:
        return _require_receipt(gate, request)
    return _checked_receipt(decisions.take(request), request)


def _require_host_gate(
    action_policies: Any, decisions: PackImportDecisions | None
) -> None:
    if not isinstance(action_policies, ActionPolicies):
        raise TypeError("action_policies must be the host's ActionPolicies")
    if not isinstance(decisions, PackImportDecisions | None):
        raise TypeError("decisions must come from decide_pack_imports")


def pack_import_authority(
    engine: Any,
    session: GraphSession,
    *,
    action_policies: ActionPolicies,
    catalog_binding: ProvisioningProvider[McpCatalogSnapshotBinding],
    serving_principal: ProvisioningProvider[str],
    decisions: PackImportDecisions | None = None,
) -> PackImportAuthorityResolver:
    """Return a policy-gated resolver for connector-pack imports.

    ``catalog_binding`` must read the current generated EG binding from the
    Arbora/MCP catalog authority.  ``serving_principal`` must read the current
    opaque EG owner principal from the authenticated EG authority.  Neither
    value is accepted from a request payload or synthesized by AU.  Both
    providers are called only after the verified session and AU policy gate
    authorize the exact connector target.  The gate is resolved for
    ``engine`` from the host's own :class:`ActionPolicies`; a caller cannot
    supply a gate of its own. ``decisions`` are the verdicts of that same gate
    for a group, from :func:`decide_pack_imports`.

    The resolver revalidates the ambient session for every invocation because
    a long-lived SDK runner may outlive the session under which it was built.
    """

    if not callable(catalog_binding) or not callable(serving_principal):
        raise TypeError(
            "catalog_binding and serving_principal must be authoritative providers"
        )
    _require_host_gate(action_policies, decisions)
    bound = resolve_session(session, required_scope=_REQUIRED_SCOPE)
    policy_gate: _Policy = action_policies.for_engine(engine)

    async def resolve(
        connector: str,
    ) -> tuple[McpCatalogSnapshotBinding, AgentLibraryMutationContext]:
        from medulla.generated.connector_pack import (
            AgentLibraryMutationContext,
            McpCatalogSnapshotBinding,
        )

        connector_id = _connector_name(connector)
        verified = resolve_session(bound, required_scope=_REQUIRED_SCOPE)
        request = _import_request(verified, connector_id)
        receipt, receipt_id = _import_receipt(policy_gate, decisions, request)

        binding = await _resolve_provider(catalog_binding, label="catalog binding")
        owner_principal = await _resolve_provider(
            serving_principal, label="serving principal"
        )
        if not isinstance(binding, McpCatalogSnapshotBinding):
            raise ProvisioningAuthorityError(
                "catalog binding is not the generated medulla contract"
            )
        if not isinstance(owner_principal, str) or not _OPAQUE_PRINCIPAL.fullmatch(
            owner_principal.strip()
        ):
            raise ProvisioningAuthorityError(
                "serving principal is not an opaque medulla principal"
            )

        caller_principal = opaque_principal(str(verified.actor.actor_id))
        policy_revision = str(verified.policy_version).strip()
        if not policy_revision:
            raise ProvisioningAuthorityError(
                "verified session has no policy revision for provisioning"
            )
        try:
            context = AgentLibraryMutationContext(
                request_id=secrets.randbits(63),
                principal=owner_principal.strip(),
                caller_principal=caller_principal,
                attempt_nonce=secrets.token_hex(32),
                tenant_id=verified.tenant,
                actor_scope=caller_principal,
                purpose_id="connector-pack:import",
                policy_revision=policy_revision,
                # Bind the AU policy receipt to this request. EG's documented
                # admitted-context step replaces this input with its current
                # owner policy digest before any durable commit.
                policy_digest=f"sha256:{receipt.request_digest}",
                policy_decision_id=receipt_id,
                idempotency_key=f"connector-pack:{connector_id}:pending",
                expected_revision=None,
                trace_id=verified.trace_context,
                created_at_ms=int(time.time() * 1000),
            )
        except Exception as exc:  # generated validation denies
            raise ProvisioningAuthorityError(
                "generated medulla mutation context is invalid"
            ) from exc
        return binding, context

    return resolve
