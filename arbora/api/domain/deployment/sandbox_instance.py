"""The sandbox instance profile: the city on real infrastructure, no production data.

ARBORA-DEPLOY-R022. One closed section of environment-neutral data: its own
namespace, a fresh engine store, the fixture fleet of ``ARBORA-FLEET-R085.2``, one
sandbox user and a gated ingress. Host names, namespace names and addresses are
``site://`` references resolved from the site profile, never written here. Every
secret reference sits under the sandbox's own path. The profile never restores a
backup, never admits auth mode ``none`` and never names a live connector.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from arbora.api.domain.deployment.genesis_environments import EnvironmentProfileError

SUPPORTED_VERSION = 1
SITE_PREFIX = "site://"
#: A secret reference of the sandbox sits under its own path.
SECRET_PREFIXES = ("vault://sandbox/", "k8s-secret://site/sandbox-")
#: The sandbox user holds read scopes and the city scopes, and nothing else.
CITY_SCOPES = frozenset({"fleet:control"})

_KEYS = {
    "version",
    "namespace",
    "store",
    "fleet",
    "identity",
    "user",
    "ingress",
    "secrets",
}


class SandboxProfileRefused(EnvironmentProfileError):
    """A sandbox instance profile fault; it carries a code and names the field."""

    def __init__(self, code: str, field: str, reason: str) -> None:
        super().__init__(f"{code}: {field}: {reason}")
        self.code = code
        self.field = field


def _section(raw: Mapping[str, Any], name: str, keys: set[str]) -> Mapping[str, Any]:
    section = raw.get(name)
    if not isinstance(section, Mapping) or set(section) != keys:
        raise SandboxProfileRefused(
            "SANDBOX_PROFILE_INVALID", name, f"needs exactly {sorted(keys)}"
        )
    return section


def _site(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.startswith(SITE_PREFIX):
        raise SandboxProfileRefused(
            "SANDBOX_PRODUCTION_REFERENCE", field, "must be a site:// reference"
        )
    return value


def validate_sandbox_profile(raw: Any) -> Mapping[str, Any]:
    """Return the profile when it is a safe sandbox profile; otherwise refuse by code."""
    if not isinstance(raw, Mapping) or set(raw) != _KEYS:
        raise SandboxProfileRefused(
            "SANDBOX_PROFILE_INVALID", "profile", f"needs exactly {sorted(_KEYS)}"
        )
    if raw["version"] != SUPPORTED_VERSION:
        raise SandboxProfileRefused("SANDBOX_PROFILE_INVALID", "version", "unsupported")
    identity = _section(raw, "identity", {"auth_mode"})
    if identity["auth_mode"] == "none":
        raise SandboxProfileRefused(
            "SANDBOX_AUTH_MODE_NONE_REFUSED",
            "identity.auth_mode",
            "an instance runs the same identity gate as every deployment",
        )
    store = _section(raw, "store", {"mode", "restore_backup"})
    if store["mode"] != "fresh" or store["restore_backup"] is not False:
        raise SandboxProfileRefused(
            "SANDBOX_PRODUCTION_REFERENCE",
            "store",
            "the store is fresh and never restores a backup",
        )
    _site(raw["namespace"], "namespace")
    ingress = _section(raw, "ingress", {"host", "gated"})
    _site(ingress["host"], "ingress.host")
    if ingress["gated"] is not True:
        raise SandboxProfileRefused(
            "SANDBOX_AUTH_MODE_NONE_REFUSED", "ingress.gated", "the ingress is gated"
        )
    user = _section(raw, "user", {"principal", "scopes"})
    _site(user["principal"], "user.principal")
    scopes = user["scopes"]
    if not isinstance(scopes, list) or not all(
        isinstance(s, str) and (s.endswith(":read") or s in CITY_SCOPES) for s in scopes
    ):
        raise SandboxProfileRefused(
            "SANDBOX_USER_SCOPE_REFUSED",
            "user.scopes",
            "read scopes and city scopes only; no admin role",
        )
    secrets = _section(raw, "secrets", {"user_credential_ref", "tls_secret_ref"})
    for name, value in secrets.items():
        if not isinstance(value, str) or not value.startswith(SECRET_PREFIXES):
            raise SandboxProfileRefused(
                "SANDBOX_PRODUCTION_REFERENCE",
                f"secrets.{name}",
                "a reference sits under the sandbox's own path",
            )
    fleet = _section(raw, "fleet", {"fixture_mode"})
    if fleet["fixture_mode"] is not True:
        raise SandboxProfileRefused(
            "SANDBOX_CONNECTOR_NOT_FIXTURE", "fleet.fixture_mode", "fixture mode only"
        )
    return raw


def rendered_plan(
    raw: Any, site: Mapping[str, str], fleet_servers: Mapping[str, str]
) -> dict[str, Any]:
    """The deployment plan of the sandbox namespace.

    ``site`` resolves each ``site://`` reference; ``fleet_servers`` maps each fixture
    server to its fixture profile (the entries of ``ARBORA-FLEET-R085.2``). A connector
    that is not a fixture refuses ``SANDBOX_CONNECTOR_NOT_FIXTURE`` naming it.
    """
    profile = validate_sandbox_profile(raw)
    for server, mode in fleet_servers.items():
        if not server.startswith("fixture-") or not mode:
            raise SandboxProfileRefused(
                "SANDBOX_CONNECTOR_NOT_FIXTURE", server, "not a fixture connector"
            )

    def resolve(reference: str, field: str) -> str:
        key = reference.removeprefix(SITE_PREFIX)
        if key not in site:
            raise SandboxProfileRefused(
                "SANDBOX_PROFILE_INVALID", field, f"site profile lacks {key}"
            )
        return site[key]

    return {
        "namespace": resolve(profile["namespace"], "namespace"),
        "store": {"empty_at_deploy": True, "restore_backup": False},
        "connectors": [
            {"server": server, "profile": fleet_servers[server], "fixture_mode": True}
            for server in sorted(fleet_servers)
        ],
        "user": {
            "principal": resolve(profile["user"]["principal"], "user.principal"),
            "scopes": sorted(profile["user"]["scopes"]),
        },
        "identity": {"auth_mode": profile["identity"]["auth_mode"]},
        "ingress": {
            "host": resolve(profile["ingress"]["host"], "ingress.host"),
            "gated_by": "identity",
        },
        "secrets": dict(profile["secrets"]),
    }
