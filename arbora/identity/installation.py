"""``arbora-identity setup``: sign-in through the configured provider (ARBORA-IDENTITY-R056).

One command, run by the installation on the host or as a job, turns a store into one that
people can sign in to. It reads everything from the configuration and asks nobody. The
serving process never runs it and lacks the right for it.

It may run again at each start. What is as configured stays untouched; what differs is
refused with the difference named, so a changed setting never changes rights silently.
"""

from __future__ import annotations

import hashlib
import json
import re
import secrets
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any

from arbora.identity.cli import (
    BOOTSTRAP_PRINCIPAL,
    CommandRefused,
    Environment,
    claim_store,
    transition,
)
from arbora.identity.first_approver import APPROVER_GROUP, ensure_approver_group
from arbora.security.role_rights import (
    ADMINISTRATOR,
    EDITOR,
    PERSON,
    role_rights,
)
from arbora.version import __version__

__all__ = [
    "SetupPlan",
    "configured_plan",
    "issuer_of",
    "provider_in_use",
    "role_mark",
    "role_scopes",
    "set_up",
    "tenant_role",
]

#: The settings that say who gets a role beside the one everybody has.
ROLE_SETTINGS = MappingProxyType(
    {
        "editor": "ARBORA_EDITOR_CLAIM",
        "administrator": "ARBORA_ADMIN_CLAIM",
        "approver": "ARBORA_APPROVER_CLAIM",
    }
)

APPROVER = "approver"
#: Approvals are decided by the members of this group, whoever put them there.
_TARGETS = MappingProxyType({APPROVER: f"group:{APPROVER_GROUP}"})


def role_scopes(registry: Any) -> Mapping[str, tuple[str, ...]]:
    """The rights of the roles that setup writes, from the declarations in ``registry``.

    None of them decides approvals: that is the approver group's.
    """
    from arbora.security.scope_registry import scope_classes

    rights = role_rights(registry, scope_classes())
    return MappingProxyType(
        {role: rights[role] for role in (PERSON, EDITOR, ADMINISTRATOR)}
    )


#: An administrator sees and cancels the work items of the whole tenant (``Admin``) and reads
#: their outcome and receipts (``Read``). Nobody gets ``Write`` on the control graph, and no
#: other role gets anything there or on all graphs.
ROLE_GRANTS: Mapping[str, tuple[Mapping[str, Any], ...]] = MappingProxyType(
    {
        ADMINISTRATOR: tuple(
            {
                "resource": {"Graph": "__control__"},
                "action": action,
                "effect": "Allow",
            }
            for action in ("Admin", "Read")
        ),
    }
)
_PRIVILEGED = frozenset({ADMINISTRATOR, APPROVER})
#: What the engine accepts as an id.
_IDENTIFIER = re.compile(r"[a-z0-9._:-]{1,256}")


@dataclass(frozen=True, slots=True)
class SetupPlan:
    """What the configuration says about the sign-in of people."""

    idp_id: str
    issuer: str
    tenant: str
    #: Role name to the ``(claim, value)`` that gives it; ``person`` needs none.
    mapped: Mapping[str, tuple[str, str]] = field(default_factory=dict)
    #: Role name to its rights, see ``role_scopes``.
    scopes: Mapping[str, tuple[str, ...]] = field(default_factory=dict)

    who_may_enter: str = ""

    def rules(self) -> list[dict[str, Any]]:
        """The engine's mapping rules; everybody of this issuer gets ``person``."""
        rules = [
            _rule("everybody", "iss", self.issuer, PERSON),
            _rule("tenant", "tenant", self.tenant, tenant_role(self.tenant)),
        ]
        for role, (claim, value) in sorted(self.mapped.items()):
            rules.append(_rule(role, claim, value, role))
        return rules

    def provider(self) -> dict[str, Any]:
        return {
            "idp_id": self.idp_id,
            "kind": "oidc",
            "display_name": self.idp_id,
            "enabled": True,
            "config_json": json.dumps({"issuer": self.issuer}, sort_keys=True),
            "email_domains": [],
            "jit_policy": "create",
            "order": 0,
            "rules": self.rules(),
        }


def tenant_role(tenant: str) -> str:
    """The engine's name for a tenant's role; a digest when the tenant is no identifier."""
    role = f"tenant:{tenant}"
    if _IDENTIFIER.fullmatch(role):
        return role
    return "tenant-sha256:" + hashlib.sha256(tenant.encode()).hexdigest()


def _rule(name: str, claim: str, value: str, role: str) -> dict[str, Any]:
    return {
        "rule_id": f"arbora-{name}",
        "claim_path": claim,
        "match_kind": "equals",
        "value": value,
        "target": _TARGETS.get(role, f"role:{role}"),
        "privileged": role in _PRIVILEGED,
    }


def configured_plan(config: Any, tenant: str, registry: Any) -> SetupPlan:
    """The plan of this installation's settings and of the operations it serves.

    Raises:
        CommandRefused: a setting can not be read, or the provider signs in anybody and no
            claim is required.
    """
    from arbora.core.environment import read_env
    from arbora.identity.deployment_settings import provider_of
    from arbora.identity.sign_in_checks import (
        SignInMisconfigured,
        check_sign_in_settings,
        who_may_enter,
    )
    from arbora.security.provider_claims import ClaimRuleInvalid, claim_and_value

    try:
        check_sign_in_settings(config)
    except SignInMisconfigured as error:
        raise CommandRefused("SETUP_SETTING_INVALID", str(error)) from None
    idp_id, issuer = provider_of(config)
    mapped = {}
    for role, setting in ROLE_SETTINGS.items():
        text = str(read_env(setting) or "").strip()
        if not text:
            continue
        try:
            claim, value = claim_and_value(setting, text)
        except ClaimRuleInvalid as error:
            raise CommandRefused("SETUP_SETTING_INVALID", str(error)) from None
        if claim not in ("roles", "groups"):
            raise CommandRefused(
                "SETUP_SETTING_INVALID", f"{setting} must begin with roles= or groups="
            )
        mapped[role] = (claim, value)
    if ADMINISTRATOR in mapped:
        # One rule is enough for a small installation; two settings separate the two.
        mapped.setdefault(APPROVER, mapped[ADMINISTRATOR])
    scopes = role_scopes(registry)
    return SetupPlan(idp_id, issuer, tenant, mapped, scopes, who_may_enter(config))


def issuer_of(provider: Mapping[str, Any]) -> str:
    """The issuer a registered provider was made for, empty when it names none."""
    try:
        held = json.loads(str(provider.get("config_json") or "{}"))
    except ValueError:
        return ""
    return str(held.get("issuer") or "") if isinstance(held, dict) else ""


def provider_in_use(
    rows: Iterable[Mapping[str, Any]] | None, idp_id: str
) -> Mapping[str, Any] | None:
    """The registered provider of this id, else one that signed people in before it.

    The engine links a person to the id of a provider and a subject. Under another id
    everybody is a new person, also when the issuer is the same.
    """
    by_id = {str(row.get("idp_id")): row for row in rows or ()}
    earlier = (row for row in by_id.values() if issuer_of(row))
    return by_id.get(idp_id) or next(earlier, None)


def _differences(held: Mapping[str, Any], wanted: Mapping[str, Any]) -> list[str]:
    """The names of what differs, never a value."""
    compared = ("idp_id", "kind", "enabled", "jit_policy")
    found = [name for name in compared if held.get(name) != wanted[name]]
    if issuer_of(held) != issuer_of(wanted):
        found.append("issuer")

    def rule_set(provider: Mapping[str, Any]) -> set[tuple[Any, ...]]:
        names = ("claim_path", "match_kind", "value", "target")
        return {
            (*(rule.get(name) for name in names), bool(rule.get("privileged")))
            for rule in provider.get("rules") or ()
        }

    if rule_set(held) != rule_set(wanted):
        found.append("rules")
    return found


def role_mark(role: str, tenant: str, scopes: Sequence[str]) -> str:
    """What a role's description says about the setup that wrote it.

    A later version sees by it whether somebody changed the role by hand since. It protects
    against nobody who may write roles.
    """
    facts = json.dumps([role, tenant, sorted(scopes), __version__])
    return f"arbora setup {__version__} sha256:{hashlib.sha256(facts.encode()).hexdigest()}"


def _require_same_role(
    role: str, present: Mapping[str, Any], scopes: list[str], grants: list[Any]
) -> None:
    """A role of this name that somebody gave other rights stays as it is."""
    found = (sorted(present.get("scopes") or ()), present.get("graph_grants") or [])
    if found != (scopes, grants):
        raise CommandRefused("SETUP_ROLE_DIFFERS", f"role {role}")


async def _ensure_role(
    env: Environment, plan: SetupPlan, role: str, present: Mapping[str, Any] | None
) -> list[str]:
    """Create ``role`` when it is missing; the names of what was created."""
    scopes = list(plan.scopes[role])
    grants = [dict(grant) for grant in ROLE_GRANTS.get(role, ())]
    if present is not None:
        _require_same_role(role, present, scopes, grants)
        return []
    request = {
        "role_id": role,
        "name": role,
        "description": role_mark(role, plan.tenant, scopes),
        "scopes": scopes,
        "graph_grants": grants,
    }
    await env.identity("access", "upsert_role", request, "done")
    return [role]


async def _ensure_roles(env: Environment, plan: SetupPlan) -> list[str]:
    """Create the missing roles; one that exists with other rights refuses."""
    rows = await env.identity("access", "list_roles", None, "roles")
    held = {str(row.get("role_id")): row for row in rows or ()}
    created = []
    for role in (PERSON, *sorted(set(plan.mapped) & set(plan.scopes))):
        created += await _ensure_role(env, plan, role, held.get(role))
    if APPROVER in plan.mapped:
        await ensure_approver_group(env)
    tenant = tenant_role(plan.tenant)
    if tenant not in held:
        # The engine makes a tenant's role when it binds the first person to it.
        request = {
            "principal_id": BOOTSTRAP_PRINCIPAL,
            "role_id": tenant,
            "change": "add",
        }
        await env.identity("access", "change_user_role", request, "done")
        created.append(tenant)
    return created


async def _ensure_provider(
    env: Environment, plan: SetupPlan, *, accept_change: bool
) -> str:
    """Register the provider; what became of it."""
    wanted = plan.provider()
    rows = await env.identity("idp", "list", None, "idps")
    held = provider_in_use(rows, plan.idp_id)
    if held is None:
        await env.identity("idp", "upsert", wanted, "done")
        return "registered"
    different = _differences(held, wanted)
    if not different:
        return "present"
    if not accept_change:
        raise CommandRefused("SETUP_PROVIDER_DIFFERS", ", ".join(different))
    if {"idp_id", "issuer"} & set(different) == {"issuer"}:
        # An equal subject of another issuer is another person: the links go first.
        # Under another id the links of the earlier provider reach nobody.
        await env.identity("idp", "remove", {"id": plan.idp_id}, "done")
    await env.identity("idp", "upsert", wanted, "done")
    return "changed"


def _require_administrator(plan: SetupPlan, mode: str) -> None:
    """Refuse an unopened store without a rule for administrators, before anything is stored.

    A provider stored without that rule would differ from the corrected settings, and the
    next run would ask to confirm a change that nobody made.
    """
    if mode != "external" and not _PRIVILEGED & set(plan.mapped):
        raise CommandRefused(
            "SETUP_NO_ADMINISTRATOR",
            "name who administers with ARBORA_ADMIN_CLAIM, for example roles=arbora-admin",
        )


async def _open_for_provider(env: Environment, plan: SetupPlan, mode: str) -> bool:
    """Bring the store to mode ``external``; whether anything was done.

    The engine asks for an administrator with a link to the provider. The claimed one is
    the emergency account and signs in on the host only, so it is linked for the length of
    this step, to a subject that no provider can issue.
    """
    if mode == "external":
        return False
    link = {
        "idp_id": plan.idp_id,
        "subject": "arbora-setup:" + secrets.token_urlsafe(32),
    }
    await env.identity(
        "idp", "link", {**link, "principal_id": BOOTSTRAP_PRINCIPAL}, "done"
    )
    try:
        # Passwords of the store open nothing beside a provider, not even for administrators.
        await transition(env, "external", local_fallback="off")
    finally:
        await env.identity(
            "idp", "unlink", {**link, "principal_id": BOOTSTRAP_PRINCIPAL}, "done"
        )
    return True


async def set_up(
    env: Environment, plan: SetupPlan, *, accept_change: bool = False
) -> dict[str, Any]:
    """Claim the store when it is new, then roles, provider and mode, in this order.

    A run that stopped is completed by the next one.
    """
    if not plan.issuer or not plan.tenant:
        raise CommandRefused("SETUP_INCOMPLETE", "an issuer and a tenant are needed")
    mode, claimed = await claim_store(env)
    if mode == "none":
        raise CommandRefused("SETUP_MODE_NONE", "this store runs without sign-in")
    _require_administrator(plan, mode)
    roles = await _ensure_roles(env, plan)
    provider = await _ensure_provider(env, plan, accept_change=accept_change)
    opened = await _open_for_provider(env, plan, mode)
    return {
        "claimed": claimed,
        "roles_created": roles,
        "provider": provider,
        "opened": opened,
        "who_may_enter": plan.who_may_enter,
    }
