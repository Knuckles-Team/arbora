"""Authority and argument checks shared by every operation transport."""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, cast

from pydantic import BaseModel, ValidationError

from arbora.api.registry import Effect, EgSchemaRef, PrincipalRule
from arbora.api.registry.spec import CALLED
from arbora.core.agent_names import with_own_work
from arbora.core.claims import freeze_claims
from arbora.security.operation_result import OpError
from arbora.security.run_carried import carried
from arbora.security.run_limits import RUN_LIMIT_EXCEEDED, RunLimits, call_name
from arbora.security.session import scopes_in_claims

_logger = logging.getLogger(__name__)
#: Bound on a logged diagnostic line (it may quote request content).
_LOG_DETAIL_CHARS = 300

FORBIDDEN_AUTHORITY = frozenset({"_actor", "_roles", "_tenant", "principal", "tenant"})
FORBIDDEN_OWNER = frozenset({"owner", "owner_ref"})


@dataclass(frozen=True, slots=True)
class PlanConfirmation:
    """The person just confirmed one held plan or one approval themselves (R918.12.2, .3).

    They signed in again at the provider for it, or they use arbora's own page on this
    machine where nobody signs in. Only the confirmation page's door makes one.
    """

    plan_ref: str
    at_ms: int
    #: How the provider says that they signed in, as far as it says so.
    method: str = ""
    #: The one approval that they confirm in place of a plan (ARBORA-OPS-R918.12.3).
    approval_id: str = ""
    #: The provider proved a second factor in the way that the installation names.
    second_factor: bool = False

    def evidence(self) -> str:
        """For the audit entry: when the person confirmed on the page, and how."""
        proved = {True: "proven", False: "not proven"}[self.second_factor]
        how = self.method or "the provider names no method"
        return f"at={self.at_ms}; {how}; second factor {proved}"


@dataclass(frozen=True, slots=True)
class _CallerFacts:
    """Authority supplied by an authenticated surface adapter, never by params."""

    principal: str
    tenant: str
    effective_scopes: frozenset[str]
    engine_claims: Mapping[str, Any]
    principal_kind: str
    authenticated: bool
    delegated: bool
    credential_kind: str
    policy_revision: str
    request_id: str = ""
    mfa_at_ms: int | None = None
    #: The client of the token of this one request; only the HTTP adapter sets it.
    client: str = ""
    #: Whether the caller asked for exactly this operation; only the HTTP and MCP adapters
    #: say so, never for an agent run, and an inner operation never keeps it.
    own_request: bool = False
    #: How a request without sign-in proved itself (``page`` or ``secret``); only the HTTP
    #: adapter sets it, from the check of that one request. ``chat`` for a message in a
    #: private chat, which only the host's chat door sets.
    admission: str = ""
    #: How the local person of an installation without sign-in sends exactly this request:
    #: ``page``, ``secret`` or ``stdio``. Empty for a run, for an operation inside another
    #: one and for everybody who signs in.
    local_way: str = ""
    #: Whether a connector's answer goes to the caller and to nobody else.
    direct: bool = False
    #: Whether a person asked for this call, as their own outermost request, through a
    #: program in which people write the message (ARBORA-OPS-R867.11).
    by_person: bool = False
    #: Whether a signed-in person sent this request themselves through such a program,
    #: whatever it asks for (ARBORA-OPS-R867.14).
    in_person: bool = False
    #: The one held plan that the person confirmed with this request.
    confirmation: PlanConfirmation | None = None
    #: Whether this is arbora itself, by the credentials that the process holds.
    own_process: bool = False
    #: Whether the host makes this one call to record its run (ARBORA-OPS-R867.15). Only the
    #: host port says so; no session and no credential does, and no inner call keeps it.
    host_record: bool = False
    session: Any = field(default=None, compare=False, repr=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "engine_claims", freeze_claims(self.engine_claims))
        object.__setattr__(self, "effective_scopes", frozenset(self.effective_scopes))


@dataclass(frozen=True, slots=True)
class VerifiedCaller(_CallerFacts):
    """A caller established by credential verification."""


@dataclass(frozen=True, slots=True)
class AnonymousCaller(_CallerFacts):
    """Explicit local admission, with no assertion of authenticated identity."""


#: Why a run is refused a right that its starter holds (ARBORA-A2A-R001.2.2.5).
NOT_IN_A_RUN = "not_carried_by_a_run"
#: What the check of a request without sign-in records for arbora's own page.
LOCAL_PAGE = "page"
#: How the host marks a message that a person wrote in a chat of their own
#: (ARBORA-MESSAGING-R007.4). It starts, follows and stops runs, and decides nothing.
CHAT = "chat"

type RequestCaller = VerifiedCaller | AnonymousCaller


SchemaValidate = Callable[[EgSchemaRef, Mapping[str, Any]], Mapping[str, Any]]


def _allows_owner_read_tenant(op: Any) -> bool:
    binding = getattr(op, "binding", None)
    return (
        getattr(binding, "kind", None) == "eg"
        and getattr(binding, "service", None) == "GetRunWorkItem"
    )


def validate_params(
    op: Any,
    params: Mapping[str, Any],
    schema_validate: SchemaValidate | None = None,
) -> BaseModel | Mapping[str, Any] | OpError:
    """Reject authority asserted in input, including nested owner fields."""

    if not isinstance(params, Mapping):
        return OpError("INVALID_ARGUMENT")
    asserted = forbidden_path(params)
    # The native owner-read contract carries the tenant as a required
    # correlation field.  It is still caller-bound at the EG dispatch seam;
    # accepting this one wire field here lets the provider schema validate the
    # complete request without turning a caller-supplied tenant into authority.
    if asserted is not None and not (
        asserted == "tenant" and _allows_owner_read_tenant(op)
    ):
        return OpError("INVALID_ARGUMENT", {"field": asserted})
    model = op.params
    if isinstance(model, EgSchemaRef):
        return _validate_provider(
            model,
            params,
            schema_validate,
            allow_owner_read_tenant=_allows_owner_read_tenant(op),
        )
    if not isinstance(model, type) or not issubclass(model, BaseModel):
        return OpError("UNAVAILABLE", {"reason": "schema binding unavailable"})
    try:
        return cast(type[BaseModel], model).model_validate(
            params, extra="forbid", context=CALLED
        )
    except ValidationError as exc:
        return OpError("INVALID_ARGUMENT", _refused_fields(exc))


def _refused_fields(exc: ValidationError) -> dict[str, Any]:
    """The refused fields, and the reason that a params model names itself."""
    errors = exc.errors(include_input=False, include_url=False)
    details: dict[str, Any] = {
        "fields": [".".join(map(str, item["loc"])) for item in errors]
    }
    named = [item["type"] for item in errors if item["type"].isupper()]
    return {**details, "reason": named[0]} if named else details


def _validate_provider(
    model: EgSchemaRef,
    params: Mapping[str, Any],
    schema_validate: SchemaValidate | None,
    *,
    allow_owner_read_tenant: bool = False,
) -> Mapping[str, Any] | OpError:
    if schema_validate is None:
        return OpError("UNAVAILABLE", {"reason": "EG schema validator unavailable"})
    try:
        validated = schema_validate(model, params)
    except ValueError as exc:
        _logger.warning(
            "provider schema %s refused params: %s",
            model,
            (str(exc).splitlines() or [type(exc).__name__])[0][:_LOG_DETAIL_CHARS],
        )
        # ARBORA-OPS-R009.4: name the fields, never the values.
        details = getattr(exc, "details", None)
        return OpError(
            "INVALID_ARGUMENT", dict(details) if isinstance(details, Mapping) else {}
        )
    except Exception:
        _logger.warning("provider schema %s is unavailable", model, exc_info=True)
        return OpError("UNAVAILABLE", {"reason": "schema authority unavailable"})
    if not isinstance(validated, Mapping):
        return OpError("INVALID_ARGUMENT")
    asserted = forbidden_path(validated)
    if asserted is not None and not (allow_owner_read_tenant and asserted == "tenant"):
        return OpError("INVALID_ARGUMENT", {"field": asserted})
    return validated


def _children(value: Any, prefix: str) -> list[tuple[Any, str, Any]]:
    """Yield (key, path, child) for one container level; scalars have none."""
    if isinstance(value, Mapping):
        return [
            (key, f"{prefix}.{key}" if prefix else str(key), child)
            for key, child in value.items()
        ]
    if isinstance(value, (list, tuple)):
        return [
            (None, f"{prefix}[{index}]", child) for index, child in enumerate(value)
        ]
    return []


def forbidden_path(
    value: Any, prefix: str = "", names: frozenset[str] = FORBIDDEN_AUTHORITY
) -> str | None:
    for key, path, child in _children(value, prefix):
        if key in names:
            return path
        nested = forbidden_path(child, path, names)
        if nested is not None:
            return nested
    return None


def authenticate(caller: RequestCaller | None) -> OpError | None:
    if isinstance(caller, AnonymousCaller):
        if not _anonymous_caller_valid(caller):
            return OpError("UNAUTHENTICATED")
    elif (
        not isinstance(caller, VerifiedCaller)
        or caller.authenticated is not True
        or caller.principal_kind not in {"human", "service"}
        or caller.engine_claims.get("auth_mode") == "none"
    ):
        return OpError("UNAUTHENTICATED")
    if _claims_match(caller) and _identity_fields_valid(caller):
        return None
    return OpError("UNAUTHENTICATED")


def _anonymous_caller_valid(caller: AnonymousCaller) -> bool:
    """Require exact local caller facts and the admitted session projection."""
    from arbora.security.anonymous import (
        POLICY,
        PRINCIPAL,
        TENANT,
        admitted_actor,
        session_context,
    )

    if (
        caller.authenticated is not False
        or caller.credential_kind != "none"
        or caller.principal_kind != "anonymous"
        or caller.principal != PRINCIPAL
        or caller.tenant != TENANT
        or caller.policy_revision != POLICY
        or caller.delegated is not False
        or caller.mfa_at_ms is not None
        or not admitted_actor(getattr(caller.session, "actor", None))
    ):
        return False
    return caller.engine_claims == freeze_claims(session_context(caller.session))


def surface_caller_admitted(caller: Any) -> bool:
    """Preserve the verified surface port, admitting only the explicit none variant.

    Full operation authentication remains in ``authenticate``. Anonymous
    surface callers additionally require its exact local-session invariant;
    an authenticated flag can never promote that variant to verified.
    """
    if isinstance(caller, AnonymousCaller):
        return authenticate(caller) is None
    return caller is not None and caller.authenticated is True


def _delegation_matches(chain: Any, delegated: bool) -> bool:
    """The verified token itself may say more than the claims: a caller can be delegated
    without a chain, never undelegated with one."""
    return delegated or not chain


def _claims_match(caller: RequestCaller) -> bool:
    claims = caller.engine_claims
    if not isinstance(claims, Mapping) or caller.principal_kind not in {
        "human",
        "service",
        "anonymous",
    }:
        return False
    return (
        claims.get("principal") == caller.principal
        and claims.get("tenant") == caller.tenant
        and _scopes_match(
            claims.get("scopes"),
            scopes_in_claims(caller.session, caller.effective_scopes),
        )
        and claims.get("policy_version") == caller.policy_revision
        and _delegation_matches(claims.get("delegation"), caller.delegated)
    )


def _scopes_match(scopes: Any, effective: frozenset[str]) -> bool:
    return (
        isinstance(scopes, (list, tuple, set, frozenset))
        and all(
            isinstance(scope, str) and bool(scope) and "*" not in scope
            for scope in scopes
        )
        and frozenset(scopes) == effective
    )


def _identity_fields_valid(caller: RequestCaller) -> bool:
    fields = (
        caller.principal,
        caller.tenant,
        caller.policy_revision,
        caller.credential_kind,
    )
    return all(isinstance(value, str) and bool(value) for value in fields) and (
        isinstance(caller.delegated, bool)
    )


def principal_rule(op: Any, caller: RequestCaller) -> OpError | None:
    rule = op.principals
    if rule not in set(PrincipalRule) or not PrincipalRule(rule).admits(
        caller.principal_kind,
        delegated=caller.delegated,
        host=caller.own_process,
        page=caller.local_way == LOCAL_PAGE,
        record=caller.host_record,
    ):
        return OpError("PRINCIPAL_NOT_ALLOWED")
    return None


def refuse_host_read_in_run(op: Any, *, inside_run: bool) -> OpError | None:
    """An agent's run never reads the placement of the whole engine.

    A run may work under a service identity, so the principal rule alone lets it in
    (ARBORA-OPS-R931.1).
    """
    admin = any(scope.startswith("admin:") for scope in op.scopes)
    return OpError("PRINCIPAL_NOT_ALLOWED") if admin and inside_run else None


def require_scopes(op: Any, caller: RequestCaller) -> OpError | None:
    missing = sorted(set(op.scopes) - with_own_work(caller.effective_scopes))
    if missing:
        return OpError("SCOPE_REQUIRED", {"missing_scopes": missing})
    return _refuse_read_outside(op, caller)


def _refuse_read_outside(op: Any, caller: RequestCaller) -> OpError | None:
    """Refuse a run the read that needs a right which no run carries, and name the right.

    A change with such a right waits for a person instead (ARBORA-A2A-R001.2.2.6).
    """
    if op.effect is not Effect.READ or not getattr(
        caller.session, "run_delegation", ""
    ):
        return None
    lacking = sorted(set(op.scopes) - carried(op.scopes))
    details = {"missing_scopes": lacking, "reason": NOT_IN_A_RUN}
    return OpError("SCOPE_REQUIRED", details) if lacking else None


def require_within_limits(
    op: Any, params: Mapping[str, Any], limits: RunLimits, *, fleet_call: bool
) -> OpError | None:
    """Refuse a call that the limits of its run do not hold (ARBORA-A2A-R034)."""
    name = call_name(str(op.id), params, fleet_call=fleet_call)
    if limits.allows(name):
        return None
    reason = "This agent run is not allowed to call this. Its limits do not change."
    return OpError(RUN_LIMIT_EXCEEDED, {"field": name, "reason": reason})


def require_tool_allowed(
    op: Any, params: Mapping[str, Any], subset: Sequence[str], *, fleet_call: bool
) -> OpError | None:
    """Refuse a call outside the tool subset the run was admitted with (ARBORA-A2A-R002.2).

    ``subset`` is the run's carried subset (empty means the routing decision selected
    none: no restriction). A fleet call is named by its ``tool`` param, any other served
    operation by its id. The refusal is ``POLICY_DENIED`` with reason ``tool_not_allowed``
    and comes before any connector or engine call.
    """
    if not subset:
        return None
    name = str(params.get("tool") or "") if fleet_call else str(op.id)
    if name in subset:
        return None
    return OpError("POLICY_DENIED", {"reason": "tool_not_allowed"})
