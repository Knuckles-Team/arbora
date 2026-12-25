"""Identity administration operations (ARBORA-IDENTITY-R018).

Every operation sends one engine ``Identity`` request through the
``IdentityAdminPort`` that the composition root binds as ``identity_admin``
(``arbora/identity/composition.py``). Arbora holds no user, role, group,
provider, session or audit record: each result is what the engine returned.
Administrator operations need the exact scope ``identity:admin``; the invoke
pipeline refuses them off the console or after a stale second-factor check
(``arbora.api.invoke.pipeline_authority.identity_gate``).
"""

from __future__ import annotations

import contextlib
import time
from collections.abc import Callable, Iterator, Mapping
from types import MappingProxyType
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from arbora.api.errors import EngineRefusal
from arbora.api.invoke.audit import recorded_effect
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops.client_sessions import HeldRecord, session_page, session_record
from arbora.api.ops.engine_calls import (
    engine_send_as_process,
    unavailable,
)
from arbora.api.ops.identity_mode import ONLY_EXTERNAL
from arbora.api.ops.workstreams import pack
from arbora.api.registry import (
    AuditClass,
    Composite,
    Effect,
    OpSpec,
    PrincipalRule,
    Surface,
    Verb,
)
from arbora.identity.client_session import session_node_id, visible_sessions
from arbora.identity.engine import ChangeUnrecorded
from arbora.identity.engine_admin import IdentityRefused
from arbora.security.run_authority import CALLER_REVOCATIONS, CallerRevocations
from arbora.security.session_revocation import (
    SessionNotOwned,
)
from arbora.security.token_age import PROVIDER_SESSION_STAYS

#: The engine replays a session end by its node write key (ARBORA-IDENTITY-R029.5).
NATIVE_IDEMPOTENCY: Mapping[str, str] = MappingProxyType(
    {"identity.sessions.revoke": "medulla:CompareAndSetNodeFields"}
)
ADMIN_SCOPE = "identity:admin"
SELF_SCOPE = "identity:self"
#: The engine scope with which the process identity reads the directory.
DIRECTORY_READ_SCOPE = "identity:read"
_PAGE = 100
_NOT_FOUND = MappingProxyType({"IDENTITY_NOT_FOUND": "USER_NOT_FOUND"})


class _P(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Empty(_P):
    pass


class Value(_P):
    value: dict[str, Any]


class UserRef(_P):
    user_id: str = Field(min_length=1, max_length=256)


class UserEnable(UserRef):
    directory_too: bool = Field(
        default=False,
        description="Also end what the directory of this person said. Only for a "
        "directory that is gone; one that still runs should enable them itself.",
    )


class PageParams(_P):
    cursor: str | None = Field(default=None, max_length=256)
    limit: int = Field(default=_PAGE, ge=1, le=500)


class UsersList(PageParams):
    query: str | None = Field(default=None, min_length=1, max_length=256)


class UserCreate(_P):
    username: str = Field(min_length=1, max_length=256)
    display_name: str | None = Field(default=None, max_length=256)
    email: str | None = Field(default=None, max_length=320)
    roles: list[str] = Field(default_factory=list, max_length=100)
    groups: list[str] = Field(default_factory=list, max_length=100)


class ServiceAccountCreate(_P):
    username: str = Field(min_length=1, max_length=256)
    display_name: str | None = Field(default=None, max_length=256)
    roles: list[str] = Field(default_factory=list, max_length=100)


class ServiceAccountRef(_P):
    service_account_id: str = Field(min_length=1, max_length=256)


class ApiKeyRevoke(_P):
    key_id: str = Field(min_length=1, max_length=256)


class RoleChange(_P):
    user_id: str = Field(min_length=1, max_length=256)
    role_id: str = Field(min_length=1, max_length=256)


class RoleUpsert(_P):
    role: str = Field(min_length=1, max_length=256)
    scopes: list[str] = Field(default_factory=list, max_length=200)
    description: str | None = Field(default=None, max_length=1024)


class GroupUpsert(_P):
    group_id: str = Field(min_length=1, max_length=256)
    name: str = Field(min_length=1, max_length=256)
    roles: list[str] = Field(default_factory=list, max_length=100)
    mfa_required: bool | None = None


class GroupMembers(_P):
    group_id: str = Field(min_length=1, max_length=256)
    add: list[str] = Field(default_factory=list, max_length=500)
    remove: list[str] = Field(default_factory=list, max_length=500)


class MappingRule(_P):
    rule_id: str = Field(min_length=1, max_length=128)
    claim_path: str = Field(min_length=1, max_length=256)
    match_kind: Literal["equals", "prefix", "regex"]
    value: str = Field(max_length=256)
    target: str = Field(pattern=r"^(role|group):.+$", max_length=256)
    privileged: bool | None = None


class ProviderUpsert(_P):
    provider_id: str = Field(min_length=1, max_length=128)
    kind: Literal["oidc", "saml", "ldap", "scim"]
    display_name: str = Field(min_length=1, max_length=256)
    enabled: bool = True
    config_json: str = Field(default="{}", max_length=16384)
    secret_ref: str | None = Field(default=None, pattern=r"^(env|openbao)://\S+$")
    email_domains: list[str] = Field(default_factory=list, max_length=100)
    jit_policy: Literal["deny", "create", "link_by_verified_email"] = "deny"
    order: int | None = Field(default=None, ge=0)
    rules: list[MappingRule] = Field(default_factory=list, max_length=200)


class ProviderRef(_P):
    provider_id: str = Field(min_length=1, max_length=128)


class MappingDryRun(ProviderRef):
    claims: dict[str, list[str]] = Field(max_length=100)


class PolicySet(_P):
    expected_epoch: int = Field(ge=0)
    password_min_chars: int | None = Field(default=None, ge=1, le=256)
    registration_policy: str | None = Field(default=None, max_length=64)
    local_fallback: str | None = Field(default=None, max_length=64)


class ModeTransition(_P):
    to: Literal["external"] = Field(description=ONLY_EXTERNAL)
    expected_epoch: int = Field(ge=0)
    issuer_kid: str = Field(min_length=1, max_length=256)
    ack: str | None = Field(default=None, max_length=256)
    local_fallback: str | None = Field(default=None, max_length=64)


class ClientRef(_P):
    session_id: str = Field(min_length=1, max_length=256)


class ClientsList(_P):
    limit: int = Field(default=_PAGE, ge=1, le=500)
    cursor: str | None = Field(default=None, max_length=512)


class SessionRevoke(_P):
    session_id: str = Field(min_length=1, max_length=256)
    reason: str = Field(default="operator_revoked", max_length=128)


class AuditExport(_P):
    from_ms: int = Field(ge=0, alias="from")
    to_ms: int = Field(ge=0, alias="to")
    cursor: str | None = Field(default=None, max_length=64)
    limit: int = Field(default=_PAGE, ge=1, le=500)


async def _send(
    context: Any,
    family: str,
    op: str,
    request: Mapping[str, Any] | None = None,
    *,
    expect: str,
    refusals: Mapping[str, str] | None = None,
) -> Any:
    port = context.services.get("identity_admin")
    if port is None:
        raise RuntimeError("identity admin port is not bound")
    try:
        return await port.identity(
            context.client,
            context.caller.engine_claims,
            family,
            op,
            request,
            expect=expect,
        )
    except IdentityRefused as refused:
        code = (refusals or {}).get(refused.code)
        if code is not None:
            raise OperationRefused(code) from None
        raise OperationRefused(
            "INVALID_ARGUMENT", {"engine_code": refused.code}
        ) from None


def _page(rows: list[Any], limit: int, key: str) -> dict[str, Any]:
    full = len(rows) >= limit and bool(rows)
    return {"next_cursor": str(rows[-1][key]) if full else None}


async def _own(context: Any, family: str, op: str, *, expect: str) -> Any:
    """One directory read of the caller's own record, made by the process identity.

    The engine lets a directory reader read it and no ordinary person, so the pipeline
    checks ``identity:self`` and the process identity reads with ``identity:read``. The
    principal is the verified caller and never a param.
    """
    try:
        reply = await engine_send_as_process(
            context,
            "Identity",
            {
                "op": {
                    "family": family,
                    "op": op,
                    "request": {"id": str(context.caller.principal)},
                }
            },
            scope=DIRECTORY_READ_SCOPE,
        )
    except EngineRefusal as refused:
        if refused.code == "IDENTITY_NOT_FOUND":
            raise OperationRefused("USER_NOT_FOUND") from None
        raise
    if not isinstance(reply, Mapping) or reply.get("kind") != expect:
        raise unavailable("engine result malformed")
    return reply["value"]


async def handle_self_get(context: Any, params: Mapping[str, Any], op: OpSpec) -> Any:
    return {"value": {"user": await _own(context, "user", "get", expect="user")}}


async def handle_self_sessions_list(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> Any:
    rows = await _own(context, "session", "list", expect="sessions")
    return {"value": {"sessions": rows}}


def _is_admin(caller: Any) -> bool:
    """Only the exact administrator scope widens the view (ARBORA-IDENTITY-R026.5)."""
    return ADMIN_SCOPE in caller.effective_scopes


async def handle_clients_list(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> Any:
    """Own sessions, or every session of the tenant for ``identity:admin``."""
    shown, more = await session_page(
        context,
        _sees(context.caller),
        limit=params["limit"],
        after=params.get("cursor"),
    )
    return {"value": {"clients": shown, "next_cursor": more}}


def _sees(caller: Any) -> Callable[[Mapping[str, Any]], bool]:
    """Whether ``caller`` may read a session record."""

    def sees(record: Mapping[str, Any]) -> bool:
        return bool(
            visible_sessions(
                [record],
                principal=str(caller.principal),
                tenant=str(caller.tenant),
                admin=_is_admin(caller),
            )
        )

    return sees


async def handle_clients_get(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> Any:
    """A foreign or unknown session answers the one ``CLIENT_NOT_FOUND`` denial."""
    node = session_node_id(str(context.caller.tenant), params["session_id"])
    held = await session_record(context, node)
    if held is None or not _sees(context.caller)(held.props):
        raise OperationRefused("CLIENT_NOT_FOUND")
    return {"value": {"client": {**held.props, "id": node}}}


async def revoke_session(
    context: Any,
    *,
    session_id: str,
    reason: str,
    admin: bool,
    registry: CallerRevocations | None = None,
) -> dict[str, Any]:
    """The served operation: revoke a named session of the tenant (admin only)."""
    registry = registry or CALLER_REVOCATIONS
    if not admin:
        raise OperationRefused("SCOPE_MISSING")
    caller = context.caller
    tenant = str(caller.tenant)
    node = session_node_id(tenant, session_id)
    principal, send = await _held_session(context, node, tenant)
    request = {"session_id": session_id, "reason": reason}
    touched = {"subject": principal, "subject_session": session_id}
    async with recorded_effect(context, "identity.sessions.revoke", request, touched):
        await send(
            context,
            "CompareAndSetNodeFields",
            {
                "node_id": node,
                "conditions_msgpack": pack({"principal": principal}),
                "updates_msgpack": pack({"ended_at_ms": int(time.time() * 1000)}),
            },
        )
        stopped = registry.revoke_caller(tenant, principal, reason)
    return {"value": {"revoked": True, "leases_stopped": stopped}}


async def _held_session(
    context: Any, node: str, tenant: str
) -> tuple[str, Callable[..., Any]]:
    """Whose session of the tenant this is and how to change it, or the absent answer."""
    held = await session_record(context, node)
    if held is None or not _counts(held, context.caller, tenant):
        raise OperationRefused(SessionNotOwned.code)
    return str(held.props.get("principal", "")), held.send


def _counts(held: HeldRecord, caller: Any, tenant: str) -> bool:
    """Whether a revocation may rest on this record.

    A record that arbora's process did not write names whomever its writer chose. It counts
    for the caller themselves only, or it could stop the runs of somebody else.
    """
    own = held.by_process or held.props.get("principal") == str(caller.principal)
    return own and held.props.get("tenant") == tenant


async def handle_sessions_revoke(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> Any:
    """Revoke a named session; every live run lease of its principal stops at once."""
    return await revoke_session(
        context,
        session_id=params["session_id"],
        reason=params["reason"],
        admin=_is_admin(context.caller),
    )


async def handle_users_list(context: Any, params: Mapping[str, Any], op: OpSpec) -> Any:
    request = {"after": params.get("cursor"), "limit": params["limit"]}
    rows = await _send(context, "user", "list", request, expect="users")
    page = _page(rows, params["limit"], "principal_id")
    query = (params.get("query") or "").casefold()
    if query:
        rows = [
            row
            for row in rows
            if any(
                query in str(row.get(field) or "").casefold()
                for field in ("username", "email", "display_name")
            )
        ]
    return {"value": {"users": rows, **page}}


async def user_record(context: Any, user_id: str) -> Any:
    """One account; an unknown one refuses ``USER_NOT_FOUND``."""
    return await _send(
        context,
        "user",
        "get",
        {"id": user_id},
        expect="user",
        refusals=_NOT_FOUND,
    )


async def handle_users_get(context: Any, params: Mapping[str, Any], op: OpSpec) -> Any:
    return {"value": {"user": await user_record(context, params["user_id"])}}


async def _create(context: Any, request: dict[str, Any], kind: str) -> Any:
    principal = await _send(
        context,
        "user",
        "create",
        {**request, "kind": kind},
        expect="principal",
        refusals={"IDENTITY_COLLISION": "USER_EXISTS"},
    )
    return {"value": principal}


async def handle_users_create(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> Any:
    request = {k: v for k, v in params.items() if v not in (None, [])}
    return await _create(context, request, "human")


async def handle_service_accounts_create(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> Any:
    request = {k: v for k, v in params.items() if v not in (None, [])}
    return await _create(context, request, "service")


async def _refused_status(
    context: Any, principal_id: str, refused: OperationRefused
) -> OperationRefused:
    """Why the engine takes no other state for this account, read after its refusal."""
    if refused.details.get("engine_code") != "IDENTITY_PRECONDITION_FAILED":
        return refused
    user = {"id": principal_id}
    held = await _send(context, "user", "get", user, expect="user")
    reasons = {"active": "LAST_ADMIN_PROTECTED", "deprovisioned": "USER_REMOVED"}
    code = reasons.get(str((held or {}).get("status")), "INVALID_ARGUMENT")
    return OperationRefused(code, refused.details if code == refused.code else {})


async def _set_status(
    context: Any, principal_id: str, status: str, **more: bool
) -> Any:
    request = {"principal_id": principal_id, "status": status, **more}
    with _says_what_is_done():
        return await _changed_status(context, request)


async def _changed_status(context: Any, request: dict[str, Any]) -> Any:
    try:
        return await _sent_status(context, request)
    except OperationRefused as refused:
        why = await _refused_status(context, request["principal_id"], refused)
        raise why from None


@contextlib.contextmanager
def _says_what_is_done() -> Iterator[None]:
    """A person who is out is never reported as an unknown outcome."""
    try:
        yield
    except ChangeUnrecorded:
        raise OperationRefused("ACCOUNT_CHANGE_UNRECORDED") from None


async def _sent_status(context: Any, request: dict[str, Any]) -> Any:
    done = await _send(
        context,
        "user",
        "set_status",
        request,
        expect="done",
        refusals=_NOT_FOUND,
    )
    who, status = request["principal_id"], request["status"]
    return {"value": {"user_id": who, "status": status, **done}}


async def handle_users_disable(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> Any:
    return await _set_status(context, params["user_id"], "disabled")


async def handle_users_enable(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> Any:
    too = params.get("directory_too", False)
    return await _set_status(context, params["user_id"], "active", directory_too=too)


async def handle_users_deprovision(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> Any:
    await _set_status(context, params["user_id"], "deprovisioned")
    return {"value": {"deprovisioned": True}}


async def handle_service_accounts_disable(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> Any:
    return await _set_status(context, params["service_account_id"], "disabled")


async def handle_service_accounts_deprovision(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> Any:
    await _set_status(context, params["service_account_id"], "deprovisioned")
    return {"value": {"deprovisioned": True}}


async def handle_service_accounts_list(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> Any:
    request = {"after": params.get("cursor"), "limit": params["limit"]}
    rows = await _send(context, "user", "list", request, expect="users")
    page = _page(rows, params["limit"], "principal_id")
    accounts = [row for row in rows if row.get("kind") == "service"]
    return {"value": {"service_accounts": accounts, **page}}


async def handle_users_unlock(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> Any:
    await _send(
        context,
        "user",
        "unlock",
        {"id": params["user_id"]},
        expect="done",
        refusals=_NOT_FOUND,
    )
    return {"value": {"user_id": params["user_id"], "locked": False}}


async def handle_users_force_logout(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> Any:
    sessions = await _send(
        context,
        "session",
        "list",
        {"id": params["user_id"]},
        expect="sessions",
        refusals=_NOT_FOUND,
    )
    live = sum(1 for row in sessions if not row.get("revoked"))
    await _send(
        context, "session", "revoke_all", {"id": params["user_id"]}, expect="done"
    )
    return {"value": {"revoked": live, "note": PROVIDER_SESSION_STAYS}}


async def handle_sessions_list(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> Any:
    rows = await _send(
        context,
        "session",
        "list",
        {"id": params["user_id"]},
        expect="sessions",
        refusals=_NOT_FOUND,
    )
    return {"value": {"sessions": rows}}


#: What a key row shows; a key's secret and its digest are never among them.
_KEY_FIELDS = (
    "key_id",
    "scopes",
    "created_at_ms",
    "last_used_at_ms",
    "expires_at_ms",
    "revoked_at_ms",
)


def _key_rows(keys: Any, principal: str) -> list[dict[str, Any]]:
    """The named fields of each key of ``principal``."""
    return [
        {field: key.get(field) for field in _KEY_FIELDS}
        for key in keys or ()
        if key.get("principal_id") == principal
    ]


async def handle_api_keys_list(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> Any:
    """The API keys of one user, revoked ones included."""
    user = {"id": params["user_id"]}
    await _send(context, "user", "get", user, expect="user", refusals=_NOT_FOUND)
    keys = await _send(context, "token", "list_api_keys", user, expect="api_keys")
    return {"value": {"api_keys": _key_rows(keys, params["user_id"])}}


async def handle_self_api_keys_list(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> Any:
    """The caller's own API keys that are not revoked."""
    keys = await _own(context, "token", "list_api_keys", expect="api_keys")
    own = _key_rows(keys, str(context.caller.principal))
    standing = [key for key in own if key.pop("revoked_at_ms") is None]
    return {"value": {"api_keys": standing}}


async def handle_api_keys_revoke(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> Any:
    await _send(
        context,
        "token",
        "revoke_api_key",
        {"id": params["key_id"]},
        expect="done",
        refusals={"IDENTITY_NOT_FOUND": "NOT_FOUND"},
    )
    return {"value": {"revoked": True}}


async def handle_roles_list(context: Any, params: Mapping[str, Any], op: OpSpec) -> Any:
    return {
        "value": {"roles": await _send(context, "access", "list_roles", expect="roles")}
    }


async def _role_change(context: Any, params: Mapping[str, Any], change: str) -> Any:
    done = await _send(
        context,
        "access",
        "change_user_role",
        {
            "principal_id": params["user_id"],
            "role_id": params["role_id"],
            "change": change,
        },
        expect="done",
        refusals={"IDENTITY_NOT_FOUND": "ROLE_UNKNOWN"},
    )
    return {
        "value": {"user_id": params["user_id"], "role_id": params["role_id"], **done}
    }


async def handle_roles_assign(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> Any:
    return await _role_change(context, params, "add")


async def handle_roles_remove(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> Any:
    return await _role_change(context, params, "remove")


async def handle_roles_upsert(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> Any:
    request = {
        "role_id": params["role"],
        "name": params["role"],
        "scopes": params["scopes"],
        "description": params.get("description"),
    }
    await _send(
        context,
        "access",
        "upsert_role",
        request,
        expect="done",
        refusals={"IDENTITY_UNKNOWN_SCOPE": "SCOPE_UNKNOWN"},
    )
    roles = await _send(context, "access", "list_roles", expect="roles")
    role = next((r for r in roles if r.get("role_id") == params["role"]), None)
    return {"value": {"role": role}}


async def handle_groups_list(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> Any:
    return {
        "value": {
            "groups": await _send(context, "access", "list_groups", expect="groups")
        }
    }


async def handle_groups_upsert(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> Any:
    await _send(
        context,
        "access",
        "upsert_group",
        {k: v for k, v in params.items() if v is not None},
        expect="done",
        refusals={"IDENTITY_INVALID": "GROUP_INVALID"},
    )
    groups = await _send(context, "access", "list_groups", expect="groups")
    group = next((g for g in groups if g.get("group_id") == params["group_id"]), None)
    return {"value": {"group": group}}


async def handle_groups_set_members(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> Any:
    refusals = {
        "IDENTITY_NOT_FOUND": "USER_NOT_FOUND",
        "IDENTITY_PRECONDITION_FAILED": "LAST_ADMIN_PROTECTED",
    }
    changed = 0
    for change, members in (("add", params["add"]), ("remove", params["remove"])):
        for member in members:
            done = await _send(
                context,
                "access",
                "change_membership",
                {
                    "group_id": params["group_id"],
                    "principal_id": member,
                    "change": change,
                },
                expect="done",
                refusals=refusals,
            )
            changed += 1 if done.get("changed") else 0
    return {"value": {"group_id": params["group_id"], "changed": changed}}


async def handle_providers_list(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> Any:
    return {"value": {"providers": await _send(context, "idp", "list", expect="idps")}}


async def handle_providers_upsert(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> Any:
    request = {
        "idp_id": params["provider_id"],
        "kind": params["kind"],
        "display_name": params["display_name"],
        "enabled": params["enabled"],
        "config_json": params["config_json"],
        "secret_ref": params.get("secret_ref"),
        "email_domains": params["email_domains"],
        "jit_policy": params["jit_policy"],
        "order": params.get("order"),
        "rules": params["rules"],
    }
    await _send(
        context,
        "idp",
        "upsert",
        request,
        expect="done",
        refusals={"IDENTITY_INVALID": "PROVIDER_INVALID"},
    )
    return {"value": {"provider_id": params["provider_id"]}}


async def handle_providers_delete(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> Any:
    await _send(
        context,
        "idp",
        "remove",
        {"id": params["provider_id"]},
        expect="done",
        refusals={"IDENTITY_NOT_FOUND": "PROVIDER_INVALID"},
    )
    return {"value": {"deleted": True}}


async def handle_providers_mapping_dry_run(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> Any:
    from arbora.identity.admin_console import dry_run_provider_rules

    providers = await _send(context, "idp", "list", expect="idps")
    provider = next(
        (p for p in providers if p.get("idp_id") == params["provider_id"]), None
    )
    if provider is None:
        raise OperationRefused("PROVIDER_INVALID")
    from arbora.identity.admin_console import AdminConsoleRefused

    try:
        return {
            "value": dry_run_provider_rules(
                provider.get("rules") or [], params["claims"]
            )
        }
    except AdminConsoleRefused as refused:
        raise OperationRefused(refused.code) from None


async def handle_policy_get(context: Any, params: Mapping[str, Any], op: OpSpec) -> Any:
    config = await _send(context, "config", "get", expect="config")
    keys = (
        "epoch",
        "password_min_chars",
        "registration_policy",
        "local_fallback",
        "idle_ms",
        "absolute_ms",
        "privileged_idle_ms",
        "privileged_absolute_ms",
    )
    return {"value": {key: config.get(key) for key in keys}}


async def handle_policy_set(context: Any, params: Mapping[str, Any], op: OpSpec) -> Any:
    request = {k: v for k, v in params.items() if v is not None}
    await _send(context, "config", "update_policy", request, expect="config")
    return await handle_policy_get(context, {}, op)


async def handle_mode_get(context: Any, params: Mapping[str, Any], op: OpSpec) -> Any:
    config = await _send(context, "config", "get", expect="config")
    return {
        "value": {
            "mode": config.get("mode"),
            "epoch": config.get("epoch"),
            "issuer_kid_current": config.get("issuer_kid_current"),
        }
    }


async def handle_mode_transition_step(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> Any:
    request = {k: v for k, v in params.items() if v is not None}
    try:
        config = await _send(context, "config", "transition", request, expect="config")
    except OperationRefused as refused:
        if refused.details.get("engine_code") in {
            "IDENTITY_EPOCH_CONFLICT",
            "IDENTITY_ILLEGAL_TRANSITION",
            "IDENTITY_PRECONDITION_FAILED",
            "MODE_TRANSITION_FORBIDDEN",
        }:
            raise OperationRefused("STEP_OUT_OF_ORDER", refused.details) from None
        raise
    return {"value": {"mode": config.get("mode"), "epoch": config.get("epoch")}}


async def handle_audit_list(context: Any, params: Mapping[str, Any], op: OpSpec) -> Any:
    request = {"after": params.get("cursor"), "limit": params["limit"]}
    rows = await _send(context, "config", "audit", request, expect="audit")
    page = _page(rows, params["limit"], "seq")
    return {"value": {"events": rows, **page}}


async def handle_audit_verify(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> Any:
    port = context.services.get("identity_admin")
    if port is None:
        raise RuntimeError("identity admin port is not bound")
    report = await port.audit_verify(context.client, context.caller.engine_claims)
    if not report.get("ok"):
        raise OperationRefused(
            "AUDIT_CHAIN_BROKEN", {"first_broken_seq": report.get("first_broken_seq")}
        )
    return {"value": report}


async def handle_audit_export(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> Any:
    request = {"after": params.get("cursor"), "limit": params["limit"]}
    rows = await _send(context, "config", "audit", request, expect="audit")
    page = _page(rows, params["limit"], "seq")
    events = [
        row for row in rows if params["from_ms"] <= row["at_ms"] <= params["to_ms"]
    ]
    return {
        "value": {
            "events": events,
            "chain_digest": rows[-1]["chain"] if rows else None,
            **page,
        }
    }


_CONSOLE = frozenset({Surface.MCP, Surface.HTTP, Surface.A2A, Surface.CONSOLE})
_ALL = frozenset({Surface.MCP, Surface.HTTP, Surface.A2A})

#: id -> (handler, params, summary, kind) where kind is self, read or admin.
_TABLE: tuple[tuple[str, str, type[_P], str, str], ...] = (
    ("identity.self.get", "handle_self_get", Empty, "Read the caller's own identity record", "self"),
    ("identity.self.sessions.list", "handle_self_sessions_list", Empty, "List the caller's own sessions", "self"),
    ("identity.self.api_keys.list", "handle_self_api_keys_list", Empty, "List the caller's own API keys", "self"),
    ("identity.clients.list", "handle_clients_list", ClientsList, "List the caller's own client sessions", "self"),
    ("identity.clients.get", "handle_clients_get", ClientRef, "Read one of the caller's own client sessions", "self"),
    ("identity.sessions.revoke", "handle_sessions_revoke", SessionRevoke, "Revoke a named session and stop its live runs", "admin"),
    ("identity.users.list", "handle_users_list", UsersList, "List users, optionally filtered by text", "read"),
    ("identity.users.get", "handle_users_get", UserRef, "Read one user", "read"),
    ("identity.users.create", "handle_users_create", UserCreate, "Create a user", "admin"),
    ("identity.users.disable", "handle_users_disable", UserRef, "Disable a user and end their sessions", "admin"),
    ("identity.users.enable", "handle_users_enable", UserEnable, "Enable a disabled user", "admin"),
    ("identity.users.unlock", "handle_users_unlock", UserRef, "Clear a user's sign-in lock", "admin"),
    ("identity.users.force_logout", "handle_users_force_logout", UserRef, "End every session of a user", "admin"),
    ("identity.users.deprovision", "handle_users_deprovision", UserRef, "Remove a user's access and keep the audit trail", "admin"),
    ("identity.sessions.list", "handle_sessions_list", UserRef, "List the sessions of a user", "read"),
    ("identity.api_keys.list", "handle_api_keys_list", UserRef, "List the API keys of a user, without any secret", "read"),
    ("identity.api_keys.revoke", "handle_api_keys_revoke", ApiKeyRevoke, "Revoke an API key", "admin"),
    ("identity.service_accounts.list", "handle_service_accounts_list", PageParams, "List service accounts", "read"),
    ("identity.service_accounts.create", "handle_service_accounts_create", ServiceAccountCreate, "Create a service account", "admin"),
    ("identity.service_accounts.disable", "handle_service_accounts_disable", ServiceAccountRef, "Disable a service account", "admin"),
    ("identity.service_accounts.deprovision", "handle_service_accounts_deprovision", ServiceAccountRef, "Deprovision a service account", "admin"),
    ("identity.roles.list", "handle_roles_list", Empty, "List roles", "read"),
    ("identity.roles.assign", "handle_roles_assign", RoleChange, "Assign a role to a user", "admin"),
    ("identity.roles.remove", "handle_roles_remove", RoleChange, "Remove a role from a user", "admin"),
    ("identity.roles.upsert", "handle_roles_upsert", RoleUpsert, "Create or change a role and its scopes", "admin"),
    ("identity.groups.list", "handle_groups_list", Empty, "List groups", "read"),
    ("identity.groups.upsert", "handle_groups_upsert", GroupUpsert, "Create or change a group", "admin"),
    ("identity.groups.set_members", "handle_groups_set_members", GroupMembers, "Add and remove group members", "admin"),
    ("identity.providers.list", "handle_providers_list", Empty, "List identity providers", "read"),
    ("identity.providers.upsert", "handle_providers_upsert", ProviderUpsert, "Create or change an identity provider", "admin"),
    ("identity.providers.delete", "handle_providers_delete", ProviderRef, "Delete an identity provider", "admin"),
    ("identity.providers.mapping_dry_run", "handle_providers_mapping_dry_run", MappingDryRun, "Preview the roles a provider's rules assign", "read"),
    ("identity.policy.get", "handle_policy_get", Empty, "Read the identity policy", "read"),
    ("identity.policy.set", "handle_policy_set", PolicySet, "Change the identity policy", "admin"),
    ("identity.mode.get", "handle_mode_get", Empty, "Read the authentication mode", "read"),
    ("identity.mode.transition_step", "handle_mode_transition_step", ModeTransition, "Change the authentication mode", "admin"),
    ("identity.audit.list", "handle_audit_list", PageParams, "List identity audit events", "read"),
    ("identity.audit.verify", "handle_audit_verify", Empty, "Verify the audit chain", "read"),
    ("identity.audit.export", "handle_audit_export", AuditExport, "Export identity audit events for a time range", "read"),
)  # fmt: skip

#: ``self`` reads that an agent run may not make; the other ones also serve a run.
_PERSON_ONLY = frozenset({"identity.self.api_keys.list"})


def _reach(op_id: str, kind: str) -> dict[str, Any]:
    """Who may call the operation, and through which surfaces."""
    person: dict[str, Any] = {"principals": PrincipalRule.HUMAN_UNDELEGATED}
    if kind != "self":
        return person | {"surfaces": _CONSOLE}
    return person if op_id in _PERSON_ONLY else {}


def operations() -> tuple[OpSpec, ...]:
    specs: list[OpSpec] = []
    for op_id, handler, params, summary, kind in _TABLE:
        admin = kind == "admin"
        common: dict[str, Any] = {
            "id": op_id,
            "verb": Verb.MANAGE if admin else Verb.ASK,
            "summary": summary,
            "examples": (summary,),
            "params": params,
            "result": Value,
            "binding": Composite(handler=f"arbora.api.ops.identity.{handler}"),
            "scopes": frozenset({SELF_SCOPE if kind == "self" else ADMIN_SCOPE}),
            "effect": Effect.ADMIN if admin else Effect.READ,
        }
        common |= _reach(op_id, kind)
        if admin:
            common["audit"] = AuditClass.EVENT
        specs.append(OpSpec(**common))
    return tuple(specs)


specs = operations
